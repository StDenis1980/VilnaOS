# SPDX-License-Identifier: GPL-3.0-or-later
"""Virtual keyboards and mice on this computer (docs/adr/0029).

A window of Sandro takes a press as the person's when it came from a real key
or pointer press (``real_input``). A program that may create an input device of
its own can make such presses too, and the window cannot tell them apart. So
for the riskiest questions (R4) the window does not take a press at all while
a virtual keyboard or mouse exists, and says why.

The kernel lists every input device in ``/proc/bus/input/devices``. Devices
made by a program through ``/dev/uinput`` sit under ``/devices/virtual/input/``;
real hardware, and the virtual machine's own devices, sit under a bus.
"""

from __future__ import annotations

import re
from pathlib import Path

LIST = Path("/proc/bus/input/devices")
MAX_BYTES = 1 << 20
VIRTUAL_PREFIX = "/devices/virtual/input/"
NAME = re.compile(r'^N: Name="(.*)"$')


def parse(text: str) -> list[str]:
    """Names of the virtual devices that type or point, from the kernel's list."""
    found: list[str] = []
    for block in text.split("\n\n"):
        name = ""
        sysfs = ""
        handlers = ""
        for line in block.splitlines():
            match = NAME.match(line)
            if match:
                name = match.group(1)
            elif line.startswith("S: Sysfs="):
                sysfs = line[len("S: Sysfs=") :].strip()
            elif line.startswith("H: Handlers="):
                handlers = line[len("H: Handlers=") :]
        types = set(handlers.split())
        types_pointing = any(t.startswith("mouse") for t in types)
        if sysfs.startswith(VIRTUAL_PREFIX) and ("kbd" in types or types_pointing):
            found.append(name or "?")
    return found


def devices(path: Path = LIST) -> list[str]:
    """The virtual keyboards and mice now; empty when the list cannot be read."""
    try:
        with path.open("rb") as fh:
            raw = fh.read(MAX_BYTES)
    except OSError:
        return []
    return parse(raw.decode("utf-8", "replace"))
