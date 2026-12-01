# SPDX-License-Identifier: GPL-3.0-or-later
"""Files the voice tests' fake fetch made in place of the real packs.

They cannot have the pinned SHA-256, so conftest.py lets only these pass
``store.pinned``; every other file is checked for real.
"""

from pathlib import Path

STAND_INS: set[Path] = set()
