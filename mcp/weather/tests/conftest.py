# SPDX-License-Identifier: Apache-2.0
"""Make ``vilna_mcp_weather`` importable on a clean tree that has only geocode.py."""

from __future__ import annotations

import sys
from pathlib import Path

SRC = Path(__file__).resolve().parents[1] / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))
