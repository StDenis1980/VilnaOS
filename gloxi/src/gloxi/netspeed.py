# SPDX-License-Identifier: GPL-3.0-or-later
"""How long a download takes at a measured speed, for consent texts.

Before Gloxi asks the person to allow a big download (a translation model, the
NPU kernels, a system update) it can say how long it takes, when the person has
just measured the speed of the internet (``speedtest_run``). This module does
not open the network; it only turns a size and a speed into words.
"""

from __future__ import annotations

import math
from gettext import gettext as _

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
