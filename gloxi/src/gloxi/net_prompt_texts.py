# SPDX-License-Identifier: GPL-3.0-or-later
"""People-facing texts for the once-per-session internet permission (D146).

This module only loads and returns strings. It does not change chat
behaviour, does not open the network and does not ask the person. A later
flow can show these texts when it asks for permission.

The English string of each key is the gettext msgid. Translations for the
fifteen languages of ADR 0009 live in ``data/net_prompt_texts.toml``, so
the prompt can be shown before the catalogues are updated.
"""

from __future__ import annotations

import tomllib
from collections.abc import Mapping
from dataclasses import dataclass
from functools import cache
from pathlib import Path

MAX_CHARS = 240
LANGUAGES = (
    "uk",
    "en",
    "es",
    "pl",
    "de",
    "fr",
    "it",
    "ro",
    "cs",
    "lt",
    "ca",
    "ca@valencia",
    "gl",
    "eu",
    "pt",
)
SCOPES = ("weather", "news", "search", "all")
# D144 names web search ``web``; the people-facing texts say "search".
SCOPE_ALIASES = {"web": "search"}
BUTTONS = ("allow_session", "once", "no")
KEYS = (
    "request.weather",
    "request.news",
    "request.search",
    "request.all",
    "sent.weather",
    "sent.news",
    "sent.search",
    "sent.all",
    "button.allow_session",
    "button.once",
    "button.no",
    "turn_off",
)
TEXTS_PATH = Path(__file__).resolve().parent / "data" / "net_prompt_texts.toml"

# The old name of the security layer, written in parts so this source is
# not itself a place to copy it from into a prompt.
FORBIDDEN_LAYER = ("her" + "kos").casefold()


class TextError(ValueError):
    """The texts file is missing, unreadable or not valid."""


@dataclass(frozen=True)
class Prompt:
    """The question, what is sent, the three buttons, and how to turn it off."""

    request: str
    sent: str
    allow_session: str
    once: str
    no: str
    turn_off: str


def normalize_lang(lang: str | None) -> str:
    """One of ``LANGUAGES`` from a code or a locale, or a folded leftover."""
    text = (lang or "").strip().replace("-", "_")
    if not text:
        return "en"
    lowered = text.casefold()
    if "valencia" in lowered:
        return "ca@valencia"
    if "." in text:
        text = text.split(".", 1)[0]
    if "@" in text:
        text = text.split("@", 1)[0]
    if "_" in text:
        text = text.split("_", 1)[0]
    code = text.casefold()
    return code if code else "en"


def normalize_scope(scope: str) -> str:
    """One of ``SCOPES``, or raise ``TextError``."""
    name = (scope or "").strip().casefold()
    name = SCOPE_ALIASES.get(name, name)
    if name not in SCOPES:
        raise TextError(f"unknown scope: {scope!r}")
    return name


def _as_tables(raw: object) -> dict[str, dict[str, str]]:
    if not isinstance(raw, dict):
        raise TextError("the texts file must be a table")
    tables: dict[str, dict[str, str]] = {}
    for group, first in raw.items():
        if not isinstance(group, str) or not isinstance(first, dict):
            raise TextError(f"unknown section: {group!r}")
        if first and all(isinstance(value, str) for value in first.values()):
            tables[group] = {str(name): value for name, value in first.items()}
            continue
        for name, value in first.items():
            key = f"{group}.{name}"
            if not isinstance(value, dict) or not all(
                isinstance(item, str) for item in value.values()
            ):
                raise TextError(f"unknown section: {key!r}")
            tables[key] = {str(lang): item for lang, item in value.items()}
    return tables


def _check_forbidden(text: str, where: str) -> None:
    if FORBIDDEN_LAYER in text.casefold():
        raise TextError(f"forbidden name in {where}")


def _check_table(key: str, table: Mapping[str, str]) -> dict[str, str]:
    missing = [lang for lang in LANGUAGES if lang not in table]
    if missing:
        raise TextError(f"{key}: missing languages: {', '.join(missing)}")
    out: dict[str, str] = {}
    for lang in LANGUAGES:
        value = table[lang]
        if not isinstance(value, str):
            raise TextError(f"{key}/{lang}: not a string")
        if any(ord(char) < 32 for char in value):
            raise TextError(f"{key}/{lang}: control character")
        if not value or value != value.strip():
            raise TextError(f"{key}/{lang}: empty or padded")
        if len(value) > MAX_CHARS:
            raise TextError(f"{key}/{lang}: longer than {MAX_CHARS} characters")
        _check_forbidden(value, f"{key}/{lang}")
        out[lang] = value
    if "en" not in out or not out["en"]:
        raise TextError(f"{key}: English gettext key is missing")
    return out


def _check_raw(raw: str) -> None:
    _check_forbidden(raw, "the texts file")


def load(path: Path | None = None) -> Texts:
    """Read and check the texts file (the shipped file if ``path`` is omitted)."""
    source = Path(path) if path is not None else TEXTS_PATH
    try:
        raw = source.read_text(encoding="utf-8")
    except OSError as exc:
        raise TextError(f"cannot read {source}: {exc}") from exc
    _check_raw(raw)
    try:
        parsed = tomllib.loads(raw)
    except tomllib.TOMLDecodeError as exc:
        raise TextError(f"invalid texts file: {exc}") from exc
    tables = _as_tables(parsed)
    missing = [key for key in KEYS if key not in tables]
    if missing:
        raise TextError(f"missing keys: {', '.join(missing)}")
    checked = {key: _check_table(key, tables[key]) for key in KEYS}
    return Texts(checked)


@cache
def default() -> Texts:
    """The shipped texts, loaded once."""
    return load()


class Texts:
    """The checked translations, ready to look up."""

    def __init__(self, tables: Mapping[str, Mapping[str, str]]) -> None:
        self._tables = {key: dict(table) for key, table in tables.items()}

    def msgid(self, key: str) -> str:
        """The English gettext key for ``key``."""
        if key not in self._tables:
            raise TextError(f"unknown key: {key!r}")
        return self._tables[key]["en"]

    def get(self, key: str, lang: str | None = "en") -> str:
        """The text for ``key`` in ``lang``, or the English key if it is unknown."""
        if key not in self._tables:
            raise TextError(f"unknown key: {key!r}")
        code = normalize_lang(lang)
        table = self._tables[key]
        if code in table:
            return table[code]
        return table["en"]

    def request(self, scope: str, lang: str | None = "en") -> str:
        """The full permission question for ``scope``, including what will go out."""
        return self.get(f"request.{normalize_scope(scope)}", lang)

    def sent(self, scope: str, lang: str | None = "en") -> str:
        """What is sent, for ``scope``, on its own."""
        return self.get(f"sent.{normalize_scope(scope)}", lang)

    def button(self, name: str, lang: str | None = "en") -> str:
        """One of the three button labels."""
        which = (name or "").strip().casefold()
        if which not in BUTTONS:
            raise TextError(f"unknown button: {name!r}")
        return self.get(f"button.{which}", lang)

    def turn_off(self, lang: str | None = "en") -> str:
        """How to turn this off for good."""
        return self.get("turn_off", lang)

    def prompt(self, scope: str, lang: str | None = "en") -> Prompt:
        """The full prompt for a later flow to show."""
        return Prompt(
            request=self.request(scope, lang),
            sent=self.sent(scope, lang),
            allow_session=self.button("allow_session", lang),
            once=self.button("once", lang),
            no=self.button("no", lang),
            turn_off=self.turn_off(lang),
        )
