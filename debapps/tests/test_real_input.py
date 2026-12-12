# SPDX-License-Identifier: GPL-3.0-or-later
from pathlib import Path

import pytest

from vilna_deb import real_input

SANDRO = Path(__file__).resolve().parents[2] / "sandro/src/sandro/real_input.py"


@pytest.mark.skipif(not SANDRO.is_file(), reason="the package tarball has no sandro/")
def test_the_file_is_the_same_as_the_security_layers():
    """One file, three packages: real_input.py is copied, never changed in one place only."""
    assert Path(real_input.__file__).read_bytes() == SANDRO.read_bytes()


def test_a_click_without_a_real_press_does_not_count():
    gate = real_input.RealInput(clock=lambda: 10.0)
    button = object()
    assert not gate.allows(button)
    gate.pointer_pressed(button)
    assert gate.allows(button)
    assert not gate.allows(button)  # each press counts once
