# SPDX-License-Identifier: GPL-3.0-or-later
"""Download time estimates for NPU and TOD consent texts and large image updates.

The existing gloxi.netspeed decides whether the last measurement is fresh and
whether an estimate can be made. This module only words that estimate in the
language of the person. It never opens the network, measures the speed, writes
anything or changes the person's answer.
"""

from __future__ import annotations

import math
import os
import re
import time
from collections.abc import Mapping
from pathlib import Path

from gloxi import netspeed

FLAG_ENV = "GLOXI_DOWNLOAD_ETA"
KINDS = ("npu", "tod", "image_update")
# An image update from 1 GB (decimal, as size_text of vilna-update-notice counts) is large.
LARGE_UPDATE_BYTES = 1_000_000_000

# Minute forms and hour forms: one, few, many (English and Spanish use one and many).
TEXT = {
    "uk": {
        "less": "Менше хвилини за вашої швидкості.",
        "about": "Приблизно {duration} за вашої швидкості.",
        "minutes": ("хвилина", "хвилини", "хвилин"),
        "hours": ("година", "години", "годин"),
        "and": "і",
    },
    "en": {
        "less": "Less than a minute at your speed.",
        "about": "About {duration} at your speed.",
        "minutes": ("minute", "minutes", "minutes"),
        "hours": ("hour", "hours", "hours"),
        "and": "and",
    },
    "es": {
        "less": "Menos de un minuto a tu velocidad.",
        "about": "Aproximadamente {duration} a tu velocidad.",
        "minutes": ("minuto", "minutos", "minutos"),
        "hours": ("hora", "horas", "horas"),
        "and": "y",
    },
}


def enabled(environment: Mapping[str, str] | None = None) -> bool:
    env = os.environ if environment is None else environment
    return env.get(FLAG_ENV) == "1"


def _language(lang: str) -> str | None:
    if not isinstance(lang, str):
        return None
    code = re.split(r"[_@. -]", lang.strip().lower(), maxsplit=1)[0]
    return code if code in TEXT else None


def _form(number: int, lang: str) -> int:
    if lang == "uk":
        last, last_two = number % 10, number % 100
        if last == 1 and last_two != 11:
            return 0
        if 2 <= last <= 4 and not 12 <= last_two <= 14:
            return 1
        return 2
    return 0 if number == 1 else 2


def _duration(seconds: float, lang: str) -> str:
    words = TEXT[lang]
    if seconds < 60:
        return str(words["less"])
    minutes = math.ceil(seconds / 60)
    hours, rest = divmod(minutes, 60)
    minute_words = words["minutes"]
    hour_words = words["hours"]
    parts = []
    if hours:
        parts.append(f"{hours} {hour_words[_form(hours, lang)]}")
    if rest:
        parts.append(f"{rest} {minute_words[_form(rest, lang)]}")
    return str(words["about"]).format(duration=f" {words['and']} ".join(parts))


def with_download_eta(
    text: str,
    kind: str,
    size_bytes: int,
    lang: str,
    folder: Path | None = None,
    *,
    now: float | None = None,
    environment: Mapping[str, str] | None = None,
) -> str:
    """Add an estimate to text, or return text unchanged.

    kind is "npu", "tod" or "image_update". An image update below
    LARGE_UPDATE_BYTES and an unsupported language leave the text as it is.
    Without folder the measurement is read where Gloxi saves it.
    """
    env = os.environ if environment is None else environment
    if not enabled(env):
        return text
    if kind not in KINDS:
        raise ValueError(f"unknown download kind: {kind!r}")
    code = _language(lang)
    if code is None:
        return text
    if (
        kind == "image_update"
        and isinstance(size_bytes, int | float)
        and not isinstance(size_bytes, bool)
        and size_bytes < LARGE_UPDATE_BYTES
    ):
        return text
    try:
        if folder is None:
            from gloxi.engine import models_dir

            folder = models_dir(dict(env))
        # One moment for every read, so the freshness check is the same for each.
        moment = time.time() if now is None else now
        if netspeed.eta_for(folder, size_bytes, now=moment) is None:
            return text
        mbit = netspeed.load_measurement(folder, now=moment)
        if mbit is None:
            return text
        seconds = netspeed.eta_seconds(size_bytes, mbit)
        if seconds is None or not math.isfinite(seconds):
            return text
        line = _duration(seconds, code)
    except (ArithmeticError, ValueError, OSError):
        # An optional estimate must not prevent the person from seeing the question.
        return text
    if not text:
        return line
    if text.endswith("\n"):
        return text + line + "\n"
    if text[-1].isspace():
        return text + line
    return f"{text} {line}"
