# SPDX-License-Identifier: GPL-3.0-or-later
"""How long a download takes at a measured speed, for consent texts.

Before Gloxi asks the person to allow a big download (a translation model, the
NPU kernels, a system update) it can say how long it takes, when the person has
just measured the speed of the internet (``speedtest_run``). This module does
not open the network; it only turns a size and a speed into words.
"""

from __future__ import annotations

import json
import math
import os
import time
from gettext import gettext as _
from pathlib import Path
from typing import Any

# Below this the person is warned that the download is slow (Mbit/s).
SLOW_MBIT = 5.0


def eta_seconds(size_bytes: int, mbit_per_second: float) -> float | None:
    """Seconds for ``size_bytes`` at ``mbit_per_second``, or ``None`` if either is unusable."""
    if (
        isinstance(size_bytes, bool)
        or isinstance(mbit_per_second, bool)
        or not isinstance(size_bytes, int | float)
        or not isinstance(mbit_per_second, int | float)
        or size_bytes <= 0
        or not math.isfinite(mbit_per_second)
        or mbit_per_second <= 0
    ):
        return None
    return size_bytes * 8 / (mbit_per_second * 1_000_000)


def eta_text(size_bytes: int, mbit_per_second: float) -> str | None:
    """A short sentence like "About 3 min at your speed.", or ``None`` without a speed."""
    seconds = eta_seconds(size_bytes, mbit_per_second)
    if seconds is None:
        return None
    if seconds < 60:
        return _("About a minute or less at your speed.")
    minutes = math.ceil(seconds / 60)
    if minutes < 90:
        return _("About {minutes} min at your speed.").format(minutes=minutes)
    hours = round(minutes / 60, 1)
    return _("About {hours} h at your speed. Consider doing this on a faster network.").format(
        hours=hours
    )


def is_slow(mbit_per_second: float) -> bool:
    return isinstance(mbit_per_second, int | float) and 0 < mbit_per_second < SLOW_MBIT


# The last measurement of the internet (speedtest_run), kept next to the models so that the
# consent texts of big downloads can say how long they take. Never measured by itself: the
# person asks for the test (R1) and this only remembers the number.
MEASUREMENT_FILE = "internet-speed.json"
MAX_AGE_SECONDS = 24 * 3600


def download_mbit(result: Any) -> float | None:
    """The download speed in a ``speedtest_run`` result (a dict, or its JSON), or ``None``."""
    if isinstance(result, str):
        try:
            result = json.loads(result)
        except (ValueError, RecursionError):
            return None
    if isinstance(result, dict) and isinstance(result.get("structuredContent"), dict):
        result = result["structuredContent"]
    if not isinstance(result, dict) or result.get("available") is not True:
        return None
    value = result.get("download_mbit_s")
    if isinstance(value, bool) or not isinstance(value, int | float):
        return None
    return float(value) if math.isfinite(value) and value > 0 else None


def save_measurement(folder: Path, mbit: float, now: float | None = None) -> None:
    """Remember ``mbit`` (owner-only file, replaced whole). Failing to write is not an error."""
    if not isinstance(mbit, int | float) or isinstance(mbit, bool):
        return
    if not math.isfinite(mbit) or mbit <= 0:
        return
    stamp = time.time() if now is None else now
    try:
        folder.mkdir(parents=True, exist_ok=True)
        path = folder / MEASUREMENT_FILE
        tmp = path.with_suffix(".tmp")
        tmp.unlink(missing_ok=True)
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_CLOEXEC, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(json.dumps({"download_mbit_s": float(mbit), "at": stamp}))
        tmp.replace(path)
    except OSError:
        return


def load_measurement(folder: Path, now: float | None = None) -> float | None:
    """The last download speed if it is less than a day old, else ``None`` (an old number
    says nothing about the network the computer is on now)."""
    try:
        data = json.loads((folder / MEASUREMENT_FILE).read_text(encoding="utf-8"))
    except (OSError, ValueError, RecursionError):
        return None
    if not isinstance(data, dict):
        return None
    mbit, at = data.get("download_mbit_s"), data.get("at")
    if isinstance(mbit, bool) or isinstance(at, bool):
        return None
    if not isinstance(mbit, int | float) or not isinstance(at, int | float):
        return None
    if not (math.isfinite(mbit) and mbit > 0 and math.isfinite(at)):
        return None
    age = (time.time() if now is None else now) - at
    return float(mbit) if 0 <= age <= MAX_AGE_SECONDS else None


def eta_for(folder: Path, size_bytes: int, now: float | None = None) -> str | None:
    """The "about N min" sentence for a download of ``size_bytes``, from the last measurement."""
    mbit = load_measurement(folder, now)
    return None if mbit is None else eta_text(size_bytes, mbit)
