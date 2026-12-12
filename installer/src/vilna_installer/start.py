# SPDX-License-Identifier: GPL-3.0-or-later
"""The first installer screen without GTK: languages, its texts, the start of the plan.

Step 0 of image/docs/installer.md works without the model: the person picks
the language of the conversation, can turn on the screen reader, and chooses
to go on with Gloxi or without the assistant. The result is the start of the
installation plan (installer.md, section 4)::

    {"version": 1, "ui": {"language": "uk", "screen_reader": false},
     "assistant": true, "confirmed_by_user": false}

The texts of this screen are in every language at once (``locale/*.po``),
because the screen changes language as soon as one is picked.
"""

from __future__ import annotations

import ast
import contextlib
import json
import locale
import os
import re
import subprocess
import sys
import tempfile
import time
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from importlib import resources
from pathlib import Path
from typing import Any

RELEASE = "Blavet"


@dataclass(frozen=True)
class Language:
    code: str  # the interface language
    name: str  # its own name, as people who speak it write it
    locale: str  # the system locale it starts from


# The fifteen languages of ADR 0009, in its order; the rest come through Weblate.
LANGUAGES: tuple[Language, ...] = (
    Language("uk", "Українська", "uk_UA.UTF-8"),
    Language("en", "English", "en_US.UTF-8"),
    Language("es", "Español", "es_ES.UTF-8"),
    Language("pl", "Polski", "pl_PL.UTF-8"),
    Language("de", "Deutsch", "de_DE.UTF-8"),
    Language("fr", "Français", "fr_FR.UTF-8"),
    Language("it", "Italiano", "it_IT.UTF-8"),
    Language("ro", "Română", "ro_RO.UTF-8"),
    Language("cs", "Čeština", "cs_CZ.UTF-8"),
    Language("lt", "Lietuvių", "lt_LT.UTF-8"),
    Language("ca", "Català", "ca_ES.UTF-8"),
    Language("ca@valencia", "Valencià", "ca_ES.UTF-8@valencia"),
    Language("gl", "Galego", "gl_ES.UTF-8"),
    Language("eu", "Euskara", "eu_ES.UTF-8"),
    Language("pt", "Português", "pt_PT.UTF-8"),
)
CODES = tuple(lang.code for lang in LANGUAGES)
MAIN_LOCALES = frozenset(lang.locale for lang in LANGUAGES)

# Any other language the system has a locale for («Other languages»). GNOME
# and the rest of openSUSE are in it; Vilna's own programs and Gloxi stay in
# English until someone translates them, and Gloxi was not checked in it.
LOCALE_RE = re.compile(r"^([a-z]{2,3})(_[A-Z]{2})?\.UTF-8(@[a-z]+)?\Z")
SUPPORTED = Path("/usr/share/i18n/SUPPORTED")

# Every text of the screen, in English (the msgids of locale/*.po).
WELCOME = "Welcome to Vilna"
RELEASE_CHIP = "Blavet release"
LEAD = (
    "Choose a language. Then I, Gloxi, will help you install the system, "
    "or you can go through the steps yourself."
)
SCREEN_READER = "Screen reader"
WITHOUT = "Without the assistant"
WITH_GLOXI = "Continue with Gloxi"
TITLE = "Install Vilna"
OTHER = "Other languages"
SEARCH = "Search for a language"
# Alt+F4 or the close button on the first screen: ask, do not just end.
QUIT_TITLE = "Quit the installer?"
QUIT_BODY = (
    "Nothing on your computer has been changed. You can start the installer again from the desktop."
)
QUIT_STAY = "Stay"
QUIT_QUIT = "Quit"
TEXTS = (
    WELCOME,
    RELEASE_CHIP,
    LEAD,
    SCREEN_READER,
    WITHOUT,
    WITH_GLOXI,
    TITLE,
    OTHER,
    SEARCH,
    QUIT_TITLE,
    QUIT_BODY,
    QUIT_STAY,
    QUIT_QUIT,
)
# Shown only in a language Vilna has no translation for, so it stays in English.
NOT_TRANSLATED = (
    "The system will be in this language. Vilna's own programs and Gloxi "
    "are not translated into it yet and will speak English; Gloxi may answer "
    "worse in this language."
)


def parse_po(text: str) -> dict[str, str]:
    """msgid → msgstr for every translated, non-fuzzy entry (as in Sandro)."""
    catalog: dict[str, str] = {}
    msgid: list[str] | None = None
    msgstr: list[str] | None = None
    current: list[str] | None = None
    fuzzy = False
    for raw in text.splitlines() + [""]:
        line = raw.strip()
        if not line:
            if msgid is not None and msgstr is not None and not fuzzy:
                key, value = "".join(msgid), "".join(msgstr)
                if key and value:
                    catalog[key] = value
            msgid = msgstr = current = None
            fuzzy = False
        elif line.startswith("#,") and "fuzzy" in line:
            fuzzy = True
        elif line.startswith("#"):
            continue
        elif line.startswith("msgid "):
            msgid = [ast.literal_eval(line[6:])]
            current = msgid
        elif line.startswith("msgstr "):
            msgstr = [ast.literal_eval(line[7:])]
            current = msgstr
        elif line.startswith('"') and current is not None:
            current.append(ast.literal_eval(line))
    return catalog


def catalog(code: str) -> dict[str, str]:
    po = resources.files("vilna_installer.locale") / f"{code}.po"
    return parse_po(po.read_text(encoding="utf-8")) if po.is_file() else {}


class Texts:
    """This screen's texts in one language; English when a text has no translation."""

    def __init__(self, code: str) -> None:
        self.code = code
        self._catalog = catalog(code)

    def __call__(self, message: str) -> str:
        return self._catalog.get(message, message)


def code_of(part: str) -> str:
    """``ca_ES.UTF-8@valencia`` → ``ca@valencia``, ``pt_PT.UTF-8`` → ``pt``.

    Valencian is the one main language told apart by a locale modifier
    (ADR 0009); every other modifier (``@euro``, ``@latin``) is dropped.
    """
    base, _, modifier = part.partition("@")
    lang = base.split(".")[0].split("_")[0]
    return f"{lang}@valencia" if lang == "ca" and modifier.startswith("valencia") else lang


def gtk_language(language: str, environ: Any = None) -> None:
    """GTK's and libadwaita's own words («Show Password») in the installer's language.

    They come from glibc gettext, which reads LANGUAGE at every lookup, so
    they follow the person's choice and not the live session's (English).
    ``language`` is a code (``uk``) or a locale (``pt_BR.UTF-8``). Programs the
    installer starts inherit it: those whose output it reads run in C.UTF-8
    (``vilna_mcp_installer.machine``).
    """
    env = os.environ if environ is None else environ
    code = language.split(".")[0].split("@")[0]
    if not code:
        return
    # GTK has Valencian words (ca@valencia) and falls back to Catalan for the rest.
    env["LANGUAGE"] = "ca@valencia:ca" if code_of(language) == "ca@valencia" else code
    if environ is None and hasattr(locale, "textdomain"):
        # glibc keeps the words it has found until the domain is set again:
        # without this, a second choice (Українська, then Polski) kept the first.
        locale.textdomain(locale.textdomain(None))


def default_language(environ: dict[str, str] | None = None) -> str:
    """The language the image was started in (boot menu sets LANG), else English."""
    env = os.environ if environ is None else environ
    for var in ("LANGUAGE", "LC_ALL", "LC_MESSAGES", "LANG"):
        for part in (env.get(var) or "").split(":"):
            code = code_of(part)
            if code in CODES:
                return code
    return "en"


def normalize_locale(name: str) -> str | None:
    """``pt_BR.UTF-8``, ``pt_BR.utf8``, ``sr_RS@latin`` (UTF-8) → ``xx_YY.UTF-8[@mod]``."""
    base, _, modifier = name.strip().partition("@")
    # "@euro" only chose the euro sign in old 8-bit charsets; in UTF-8 it is
    # the same locale (pt_PT.UTF-8@euro showed as a second, raw entry).
    if modifier == "euro":
        modifier = ""
    lang, _, charset = base.partition(".")
    if charset and charset.lower().replace("-", "") != "utf8":
        return None
    result = f"{lang}.UTF-8" + (f"@{modifier}" if modifier else "")
    return result if LOCALE_RE.match(result) else None


def parse_supported(text: str) -> list[str]:
    """UTF-8 locales from glibc's SUPPORTED list (``name charset`` per line)."""
    found = []
    for line in text.splitlines():
        parts = line.split()
        if len(parts) == 2 and parts[1] == "UTF-8" and (loc := normalize_locale(parts[0])):
            found.append(loc)
    return found


def system_locales(supported: Path = SUPPORTED) -> list[str]:
    """Every UTF-8 locale the system can use: SUPPORTED, else ``locale -a``."""
    try:
        found = parse_supported(supported.read_text(encoding="utf-8"))
    except OSError:
        found = []
    if not found:
        try:
            out = subprocess.run(
                ["locale", "-a"], capture_output=True, text=True, timeout=10, check=False
            ).stdout
        except (OSError, subprocess.SubprocessError):
            out = ""
        found = [loc for line in out.splitlines() if (loc := normalize_locale(line))]
    return sorted(set(found))


def other_languages(
    locales: Iterable[str], name_of: Callable[[str], str | None]
) -> list[tuple[str, str]]:
    """(locale, its own name) for every locale but the main ones, by name."""
    rows = []
    for loc in set(locales):
        if loc in MAIN_LOCALES or not LOCALE_RE.match(loc):
            continue
        rows.append((loc, name_of(loc) or loc))
    return sorted(rows, key=lambda row: (row[1].casefold(), row[0]))


def language_of(locale: str) -> str:
    match = LOCALE_RE.match(locale)
    if match is None:
        raise ValueError(f"not a UTF-8 locale: {locale!r}")
    return match.group(1)


def start_plan(
    language: str, screen_reader: bool, assistant: bool, locale: str | None = None
) -> dict[str, Any]:
    """The start of the plan: one of the main languages, or any locale of the system."""
    if language in CODES and locale is None:
        locale = next(lang.locale for lang in LANGUAGES if lang.code == language)
    elif locale is None:
        raise ValueError(f"unknown language {language!r}; one of {', '.join(CODES)} or a locale")
    elif language_of(locale) != language:
        raise ValueError(f"locale {locale!r} is not in language {language!r}")
    return {
        "version": 1,
        "ui": {
            "language": language,
            "locale": locale,
            "translated": language in CODES,
            "screen_reader": bool(screen_reader),
        },
        "assistant": bool(assistant),
        "confirmed_by_user": False,  # only the Sandro screen sets it (installer.md 1.4)
    }


# A row of «Other languages» does nothing for this long after the dialog
# opens under the pointer (welcome.py, _on_other).
PICK_GUARD_MS = 500


def pick_allowed(opened_us: int, now_us: int) -> bool:
    """Whether a row activated at ``now_us`` (GLib monotonic µs) counts."""
    return now_us - opened_us >= PICK_GUARD_MS * 1000


# The local model (vilna-llm.service, ADR 0025) is ~2.5 GB. On the live
# image it is read from the USB stick, and while it loads every other read
# waits: started at login, it kept the installer window off the screen for
# almost three minutes (VM test of Build3.2, 2026-11-10; idle I/O priority
# is lost on the loop devices under squashfs). So the installer wakes the
# model itself, once its own window is on the screen, and the conversation
# says «Gloxi is waking up…» until it answers.
MODEL_WAKE_DELAY_S = 3
MODEL_WAKE_COMMAND = (
    "systemctl",
    "start",
    "--no-block",
    "--no-ask-password",
    "vilna-llm.service",
)


# The live image starts in UTC, and the top bar showed UTC time on a real
# laptop although its clock was right (KLX, Build10.11, 2026-11-17). Once
# the plan has a time zone, the live session takes it too; the installed
# system gets it from the plan either way (engine.py).
TIME_ZONE_COMMAND = ("timedatectl", "--no-ask-password", "set-timezone")
TIME_ZONE_RE = r"[A-Za-z0-9_+-]+(/[A-Za-z0-9_+-]+)*"
ZONEINFO = Path("/usr/share/zoneinfo")
_live_zone: dict[str, str] = {}


def follow_time_zone(
    plan: dict[str, Any],
    run: Callable[..., object] = subprocess.run,
    zoneinfo: Path = ZONEINFO,
) -> bool:
    """Set the live session's time zone to the plan's; True when it was asked to change."""
    zone = (plan.get("locale") or {}).get("timezone") if isinstance(plan, dict) else None
    if not isinstance(zone, str) or not re.fullmatch(TIME_ZONE_RE, zone):
        return False
    if zone == _live_zone.get("zone") or not (zoneinfo / zone).is_file():
        return False
    try:
        run([*TIME_ZONE_COMMAND, zone], check=False, timeout=10)
    except (OSError, subprocess.SubprocessError):
        return False
    _live_zone["zone"] = zone
    return True


# The live session has only the «us» layout. Chosen on the first screen,
# Ukrainian could not be typed until the language step of the conversation
# was over (KLX, Build10.11, 2026-11-17): the layout of the chosen language
# goes first in the session's input sources at once, «us» stays.
INPUT_SOURCES_SCHEMA = "org.gnome.desktop.input-sources"


def session_input_sources(
    current: list[tuple[str, str]], language: str
) -> list[tuple[str, str]] | None:
    """The session's input sources with the language's layout first; None: nothing to change."""
    from vilna_mcp_installer.machine import KEYBOARD_OF

    layout = KEYBOARD_OF.get(language)
    if layout is None:
        return None
    wanted = ("xkb", layout)
    if current and current[0] == wanted:
        return None
    rest = [source for source in current if source != wanted]
    if not any(source[0] == "xkb" for source in rest) and layout != "us":
        rest.append(("xkb", "us"))
    return [wanted, *rest]


LOCALE_SCHEMA = "org.gnome.system.locale"


def session_region(current: str, language: str) -> str | None:
    """The date, number and country setting of the live session for the chosen language.

    The live image starts with en_US and a UTC clock, so the weather card
    showed Washington on a Ukrainian screen (VM test Build15.30). A region the
    person (or the image) has set already stays; None: nothing to change.
    """
    from vilna_mcp_installer.machine import LOCALE_OF

    wanted = LOCALE_OF.get(language)
    if wanted is None or current:
        return None
    return wanted


def log(event: str, out: Callable[[str], object] | None = None) -> None:
    """One line on stderr (the session journal) with the seconds since boot.

    The live image is slow in ways a test machine is not; these lines say where
    the time went on a check of the live image, without a debugger.
    """
    try:
        since_boot = time.clock_gettime(time.CLOCK_BOOTTIME)
    except (AttributeError, OSError):  # not Linux
        since_boot = time.monotonic()
    line = f"vilna-installer: {since_boot:.1f} s after boot: {event}"
    if out is not None:
        out(line)
        return
    with contextlib.suppress(OSError, ValueError):  # no stderr: no log, still no crash
        print(line, file=sys.stderr, flush=True)


def wake_model(run: Callable[..., object] = subprocess.run) -> bool:
    """Ask systemd to start the local model; never wait for it, never ask."""
    try:
        run(list(MODEL_WAKE_COMMAND), check=False, timeout=10)
    except (OSError, subprocess.SubprocessError):
        return False
    return True


# The Vilna mark sits in the bottom-left corner of the Blavet wallpapers,
# up to 6.5 % of the width from the left and from 90 % of the height down.
# Cropping the same share from the left and the bottom keeps 16:9 and the
# feather fan in the top-right corner.
WALLPAPER_CORNER_CROP = 0.12


def wallpaper_crop(width: int, height: int) -> tuple[int, int, int, int]:
    """(x, y, width, height) of the wallpaper the first screen shows."""
    left = round(width * WALLPAPER_CORNER_CROP)
    bottom = round(height * WALLPAPER_CORNER_CROP)
    return left, 0, max(1, width - left), max(1, height - bottom)


def default_plan_path() -> Path:
    base = os.environ.get("XDG_RUNTIME_DIR") or tempfile.gettempdir()
    return Path(base) / "vilna-installer" / "plan.json"


def write_plan(plan: dict[str, Any], path: Path) -> None:
    """Atomically, readable by the person only: the plan will hold their choices."""
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=".plan-")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(plan, f, ensure_ascii=False, indent=2)
            f.write("\n")
        os.replace(tmp, path)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise
