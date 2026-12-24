#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Build the list of city names the weather tool uses to undo grammatical case.

The data are from GeoNames (https://www.geonames.org/, CC BY 4.0), taken as the
``geonamescache`` package on PyPI redistributes them. Cities of the world with
at least 5000 people and cities of Europe with at least 1000 are read; only
names in Latin and Cyrillic letters are kept, one per line, lowercase.

To refresh the data (each quarter, with the image)::

    pip download --no-deps geonamescache==3.0.2
    python3 tools/build_city_names.py geonamescache-3.0.2-py3-none-any.whl

A newer version of the package needs its SHA-256 written in ``WHEELS``.
Nothing is read from the network and no code of the wheel is run.
"""

from __future__ import annotations

import gzip
import hashlib
import json
import sys
import unicodedata
import zipfile
from pathlib import Path

WHEELS = {
    "geonamescache-3.0.2-py3-none-any.whl": (
        "b830e8942f2d58c7e68782dcf4dff2ffe8c4104a35ee881ed1ad4023cefcdba4"
    ),
}
OUTPUT = (
    Path(__file__).resolve().parent.parent
    / "mcp/weather/src/vilna_mcp_weather/data/city_names.txt.gz"
)
MAX_NAME = 80


def usable(name: str) -> bool:
    """A name a person could type: Latin or Cyrillic, not an airport code."""
    if not 2 <= len(name) <= MAX_NAME or not name.isprintable():
        return False
    # Romanizations of other scripts ("lbwb", "beuleuno") start in lowercase.
    if not (name[0].isupper() or name.startswith(("l'", "l’", "'"))):
        return False
    if len(name) <= 4 and name.isupper():
        return False
    return all(
        not ch.isalpha() or unicodedata.name(ch, "").startswith(("LATIN", "CYRILLIC"))
        for ch in name
    )


def fold(name: str) -> str:
    """The form the list keeps and ``vilna_mcp_weather.cities`` looks up."""
    text = unicodedata.normalize("NFC", name).casefold()
    return " ".join(text.replace("’", "'").replace("ʼ", "'").split())


def names(wheel: Path) -> set[str]:
    with zipfile.ZipFile(wheel) as archive:

        def load(member: str) -> dict:
            return json.loads(archive.read(f"geonamescache/data/{member}.json"))

        europe = {c for c, v in load("countries").items() if v.get("continentcode") == "EU"}
        rows = list(load("cities5000").values())
        rows += [v for v in load("cities1000").values() if v["countrycode"] in europe]
    return {
        fold(name)
        for row in rows
        for name in (row["name"], *row.get("alternatenames", ()))
        if isinstance(name, str) and usable(name)
    }


def main(argv: list[str]) -> int:
    if len(argv) != 1:
        print(__doc__, file=sys.stderr)
        return 2
    wheel = Path(argv[0])
    wanted = WHEELS.get(wheel.name)
    if wanted is None or hashlib.sha256(wheel.read_bytes()).hexdigest() != wanted:
        print(f"{wheel.name}: not a wheel listed in WHEELS with this SHA-256", file=sys.stderr)
        return 1
    found = sorted(names(wheel))
    text = "\n" + "\n".join(found) + "\n"
    OUTPUT.parent.mkdir(parents=True, exist_ok=True)
    # mtime=0 and no file name in the header: the same input gives the same bytes.
    with OUTPUT.open("wb") as raw, gzip.GzipFile("", "wb", 9, raw, mtime=0) as out:
        out.write(text.encode("utf-8"))
    print(f"{len(found)} names, {OUTPUT.stat().st_size} bytes: {OUTPUT}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
