# SPDX-License-Identifier: GPL-3.0-or-later
"""Whatever bytes a downloaded file has, reading it is a DebError or a package."""

import contextlib
import random

from helpers import make_deb

from vilna_deb import debfile


def test_random_damage_never_crashes(tmp_path):
    good = make_deb(tmp_path / "a.deb", packing="gz").read_bytes()
    rng = random.Random(34)
    target = tmp_path / "x.deb"
    for _ in range(400):
        data = bytearray(good)
        for _ in range(rng.randint(1, 8)):
            data[rng.randrange(len(data))] = rng.randrange(256)
        if rng.random() < 0.3:
            data = data[: rng.randrange(len(data))]
        target.write_bytes(bytes(data))
        with contextlib.suppress(debfile.DebError):
            debfile.read(target)


def test_empty_and_tiny_files(tmp_path):
    target = tmp_path / "x.deb"
    for data in (b"", b"!", b"!<arch>\n", b"!<arch>\n" + b" " * 60):
        target.write_bytes(data)
        with contextlib.suppress(debfile.DebError):
            debfile.read(target)
