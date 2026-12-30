# SPDX-License-Identifier: GPL-3.0-or-later
"""Extra braces around translation markers and markers added by the translation model.

All texts are invented and the engines are fake: no model, no network.
"""

from __future__ import annotations

import random

import pytest
from test_translate_markers_fuzz import FB, MutatingMadlad, madlad

from gloxi import translate_madlad as tm
from gloxi.numbers import markers_kept, mask, protected, unmask


@pytest.mark.parametrize(
    "answer",
    ["Pagar {{1}} ahora.", "Pagar {{1} ahora.", "Pagar {1}} ahora.",
     "Pagar {{{1}}} ahora.", "Pagar {{ 1 }} ahora."],
)  # fmt: skip
def test_extra_braces_around_a_marker_send_the_raw_text_again(answer):
    masked = mask("Pay 40 now.")
    assert masked.text == "Pay {1} now."
    assert not markers_kept(masked, answer)
    assert unmask(masked, answer) is None
    calls: list[str] = []

    def engine(text, language):
        calls.append(text)
        return answer if len(calls) == 1 else FB + text

    assert protected(engine)("Pay 40 now.", "es") == FB + "Pay 40 now."
    assert calls == [masked.text, "Pay 40 now."]


@pytest.mark.parametrize(
    "source",
    ["Open {40", "Close 40}", "Open {{40", "Close 40}}", "Use {name}40",
     "Use 40{name}", "From 40}{41 to the mill", "=CONCAT({x},3) and 9",
     "From 40 to 41"],
)  # fmt: skip
def test_braces_that_were_in_the_source_are_kept(source):
    masked = mask(source)
    assert masked.values
    assert markers_kept(masked, masked.text)
    assert unmask(masked, masked.text) == source


def test_more_braces_than_the_source_had_are_refused():
    masked = mask("Open {40")
    assert masked.text == "Open {{1}"
    assert unmask(masked, "Abrir {{{1}") is None


def test_moved_and_spaced_markers_still_give_their_values():
    masked = mask("From 40 to 41")
    assert unmask(masked, "Hasta { 2 } desde {1}") == "Hasta 41 desde 40"


def engine_for(answer: str):
    return madlad(MutatingMadlad(lambda text, rng: answer, random.Random(0)))


@pytest.mark.parametrize(
    ("source", "answer"),
    [("Total: 5 apples.", "Total: 5 manzanas. {5}"),
     ("Total: 5 apples.", "Total: 5 manzanas. { 5 }"),
     ("Total: 5 apples.", "Total: 5 manzanas. {0}"),
     ("Total: 5 apples.", "Total: 5 manzanas. {00}"),
     ("No numbers here.", "Sin numeros aqui. {0}"),
     ("Hello {5}, pay 5.", "Hola {5}, paga 5. {5}"),
     ("Total {1}.", "Total {1} y {1}.")],
)  # fmt: skip
def test_translation_model_refuses_markers_it_added(source, answer):
    with pytest.raises(ValueError, match="added a marker"):
        engine_for(answer).translate(source, "es")


@pytest.mark.parametrize(
    ("source", "answer"),
    [("Hello {5}, pay 5.", "Hola {5}, paga 5."),
     ("Hello {5} and {5}.", "Hola { 5 } y {5}."),
     ("Hello {name}, pay 5.", "Hola {name}, paga 5."),
     ("Meet on 3 March at 10:00.", "Encuentro el 3 de marzo a las 10."),
     ("Departs at 10:30.", "Salida a las 10.30."),
     ("From 3 March to 5 March.", "Del 3 al 5 de marzo.")],
)  # fmt: skip
def test_translation_model_keeps_valid_answers(source, answer):
    assert engine_for(answer).translate(source, "es") == answer


@pytest.mark.parametrize("suffix", [" {5}", " { 5 }", " {0}"])
def test_chain_uses_the_fallback_when_the_retry_adds_a_marker(suffix):
    source = "Total: 5 apples."

    def mutate(text, rng):
        return text + suffix

    calls: list[str] = []

    def fallback(text, language):
        calls.append(text)
        return FB + text

    model = madlad(MutatingMadlad(mutate, random.Random(0)))
    assert tm.chain(protected(model.translate), fallback)(source, "es") == FB + source
    assert calls == [source]


def test_a_very_long_added_marker_is_refused_without_reading_it_as_a_number():
    answer = "Total: 5 manzanas {" + "1" * 5000 + "}"
    with pytest.raises(ValueError):
        engine_for(answer).translate("Total: 5 apples.", "es")


@pytest.mark.xfail(strict=True, reason="D344: separated or fullwidth outer braces are accepted")
@pytest.mark.parametrize("answer", ["Pagar { {1} } ahora.", "Pagar ｛{1}｝ ahora."])
def test_other_outer_braces_around_a_marker_are_refused(answer):
    assert unmask(mask("Pay 40 now."), answer) is None


@pytest.mark.xfail(strict=True, reason="D344: the chat model's retry may add a marker")
def test_chat_retry_does_not_keep_an_added_marker():
    def engine(text, language):
        return "sin marcadores" if text == "Pay {1}." else "Pagar 5. {5}"

    assert mask("Pay 5.").text == "Pay {1}."
    assert "{5}" not in protected(engine)("Pay 5.", "es")
