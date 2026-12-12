# SPDX-License-Identifier: GPL-3.0-or-later
from gloxi import translate as translate_mod
from gloxi.bench import translate_scenario as ts
from gloxi.translate import LANGUAGES


class Echo:
    """A stand-in model that answers with a fixed text and records the prompt."""

    def __init__(self, answer: str) -> None:
        self.answer = answer
        self.systems: list[str] = []

    def complete(self, messages):
        self.systems.append(messages[0]["content"])
        return self.answer


def test_every_term_has_every_language():
    assert set(ts.TARGETS) == set(LANGUAGES) - {"en"}
    for _, terms, _ in ts.CASES.values():
        for term in terms:
            assert set(ts.TERMS[term]) == set(ts.TARGETS)


def test_the_real_bad_answer_fails_and_the_good_one_passes():
    good = "Попередження про помірний дощ. Північне узбережжя Валенсії"
    bad = "Середній дощовий наголос. Північний літорал Валентини"
    assert ts.check("rain", "uk", good) == ([], [])
    failed, missing = ts.check("rain", "uk", bad)
    assert {"terms", "forbid"} <= set(failed) and "valencia" in missing


def test_numbers_must_be_kept():
    failed, _ = ts.check("heat", "es", "Aviso de calor: hasta 4 grados en Murcia.")
    assert "numbers" in failed


def test_glossary_is_off_in_its_own_run_and_restored_after():
    before = dict(translate_mod.GLOSSARY)
    client = Echo("Попередження про помірний дощ. Північне узбережжя Валенсії")
    items = ts.run(client, ["uk"])
    assert before == translate_mod.GLOSSARY
    with_glossary = [s for s, i in zip(client.systems, items, strict=True) if i.glossary]
    without = [s for s, i in zip(client.systems, items, strict=True) if not i.glossary]
    assert all("помірний" in s for s in with_glossary)
    assert not any("помірний" in s for s in without)
    assert "uk" in ts.report(items)
