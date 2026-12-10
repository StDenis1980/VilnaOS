# SPDX-License-Identifier: GPL-3.0-or-later
"""A gate that needs no GPU: the picker must keep offering the function a message needs.

Gloxi shows the model at most eight program functions, chosen from the words of
the message. If a change to the picker, to ``program_words.toml``, or to what a
program lists makes the needed function drop out of that set, the model cannot
call it, whatever the model is. ``gloxi.bench.pick`` measures this offline on
every case in all fifteen languages; this test fails when a language offers the
needed function in fewer cases than ``data/pick_floor.json`` records.

The floor only goes up: when a change fixes cases, run
``python -m gloxi.bench --tasks pick --json`` and raise the numbers.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from helpers import needs_checkout

from gloxi.bench import pick

FLOOR = json.loads((Path(__file__).parent / "data" / "pick_floor.json").read_text("utf-8"))


@pytest.fixture(scope="module")
def measured():
    return pick.run()


@needs_checkout
@pytest.mark.parametrize("mode", ["isolated", "sequential"])
def test_no_language_offers_the_needed_function_less_often(measured, mode):
    worse = {}
    for lang, bucket in measured[mode]["by_language"].items():
        floor = FLOOR[mode].get(lang)
        if floor is not None and bucket["hit"] < floor:
            worse[lang] = f"{bucket['hit']} of {bucket['total']}, floor {floor}"
    assert not worse, (
        f"{mode}: the needed function is offered less often: {worse}. "
        "Misses: "
        + "; ".join(
            f"{m['lang']} {m['intent']} «{m['text']}»"
            for m in measured[mode]["misses"]
            if m["lang"] in worse
        )
    )


@needs_checkout
def test_every_language_of_gloxi_has_a_floor():
    assert set(pick.LANGUAGES) <= set(FLOOR["isolated"]) & set(FLOOR["sequential"])
