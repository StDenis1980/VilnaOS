# SPDX-License-Identifier: GPL-3.0-or-later
"""Number and marker checks of translation: changed numbers, absurd markers,
outer braces and the retry without markers (D366: F2, F3, F4 and two D344 findings).

All texts are invented and the engines are fake: no model, no network.
The must-not-trigger cases are legitimate translations in which numbers or markers
are written differently but correctly, and texts without markers.
"""

from __future__ import annotations

import random

import pytest
from test_translate_markers_fuzz import FB, FakeClient, MutatingMadlad, madlad

from gloxi import translate as translate_mod
from gloxi import translate_madlad as tm
from gloxi.numbers import markers_kept, mask, protected, unmask


def engine_for(answer: str):
    return madlad(MutatingMadlad(lambda text, rng: answer, random.Random(0)))


def chat(answers):
    """A chat model that gives ``answers`` in turn and records what it was asked."""
    asked: list[str] = []

    def reply(messages):
        asked.append(messages[-1]["content"])
        return answers[min(len(asked), len(answers)) - 1]

    client = FakeClient(reply)
    return protected(lambda t, lang: translate_mod.translate(client, t, lang)), asked


# --- F2: changed numbers are refused ---------------------------------------------------


@pytest.mark.parametrize(
    ("source", "answer"),
    [("Between 7 and 9 km.", "Entre 9 y 7 km."),
     ("Aviso del 4 de abril a las 08:45.", "Aviso del 8 de abril a las 04:45."),
     ("Low -12 °C tonight.", "Mínima 12 °C esta noche."),
     ("Low \u221212 °C tonight.", "Mínima 12 °C esta noche."),
     ("2 + 2 = 4", "2 = 4"),
     ("2,5 kg", "5,2 kg"),
     ("On 2025-03-04.", "El 2025-04-03."),
     ("Rooms 101 and 102.", "Habitaciones 101 y 101."),
     ("Bus 14 at 6:15.", "Autobús 14 a las 6:15 y 7:15.")],
)  # fmt: skip
def test_changed_numbers_are_refused(source, answer):
    assert not tm.numbers_kept(source, answer)


@pytest.mark.parametrize(
    ("source", "answer"),
    [("Sale a las 08:45.", "Departs at 08.45."),
     ("Viento desde las 07:00.", "Wind from 07."),
     ("Reunión el 4 de abril a las 9:00.", "Meeting on 4 April at 9."),
     ("Сума 2 500 грн.", "Suma 2,500 UAH."),
     ("Сума 2 500 грн.", "Summe 2.500 UAH."),
     ("Precio 1.234,50 €.", "Price 1,234.50 €."),
     ("Зустріч 04.03.2025.", "Meeting on 2025-03-04."),
     ("Meeting on 2025-03-04.", "Reunión el 4/3/2025."),
     ("Mínima -12 °C.", "Low \u221212 °C."),
     ("Rango de 3-5 días.", "Range of 3-5 days."),
     ("Casos de COVID-19: 8.", "COVID-19 cases: 8."),
     ("Peso 0,5 kg.", "Weight 0.5 kg."),
     ("Descuento del 15 %.", "Discount of 15%."),
     ("Sin números aquí.", "No numbers here."),
     ("Hola {1}, paga {2}.", "Hello {2}, pay {1}.")],
)  # fmt: skip
def test_numbers_written_differently_but_correctly_are_kept(source, answer):
    assert tm.numbers_kept(source, answer)


def test_madlad_refuses_a_swapped_date_and_keeps_a_rewritten_one():
    with pytest.raises(ValueError, match="changed a number"):
        engine_for("On 2025-04-03.").translate("On 2025-03-04.", "en")
    assert engine_for("Reunión el 4/3/2025.").translate("Meeting on 2025-03-04.", "es")


# --- F4: an absurdly long marker ---------------------------------------------------------


@pytest.mark.parametrize("marker", ["{" + "7" * 5000 + "}", "{" + "9" * 40 + "}",
                                    "{ " + "3" * 12 + " }"])  # fmt: skip
def test_an_absurd_marker_is_refused_without_error(marker):
    masked = mask("Pay 40 now.")
    assert not markers_kept(masked, "Pagar " + marker + " ahora.")
    assert unmask(masked, "Pagar " + marker + " ahora.") is None


def test_a_marker_with_leading_zeros_still_gives_its_value():
    assert unmask(mask("Pay 40 now."), "Pagar {0001} ahora.") == "Pagar 40 ahora."


# --- D344: outer braces set off by spaces or fullwidth ------------------------------------


@pytest.mark.parametrize(
    "answer",
    ["Pagar { {1} } ahora.", "Pagar \uff5b{1}\uff5d ahora.", "Pagar \uff5b {1} \uff5d ahora.",
     "Pagar {\u00a0{1}\u00a0} ahora.", "Pagar {{1} ahora.", "Pagar {1} } ahora."],
)  # fmt: skip
def test_outer_braces_of_any_kind_are_refused(answer):
    masked = mask("Pay 40 now.")
    assert unmask(masked, answer) is None
    assert (
        protected(lambda t, lang: answer if t != "Pay 40 now." else FB + t)("Pay 40 now.", "es")
        == FB + "Pay 40 now."
    )


@pytest.mark.parametrize(
    ("source", "answer", "expected"),
    [("From 40 to 41", "{2} {1}", "41 40"),
     ("From 40 to 41", "Hasta { 2 }, desde {1}.", "Hasta 41, desde 40."),
     ("Open {40", "Abrir {{1}", "Abrir {40"),
     ("Pay 40 now.", "Pagar {1} ahora.", "Pagar 40 ahora."),
     ("Use 40{name}", "Usa {1}{name}", "Usa 40{name}")],
)  # fmt: skip
def test_neighbouring_and_source_braces_are_not_outer_braces(source, answer, expected):
    assert unmask(mask(source), answer) == expected


# --- F3 and D344: the retry without markers -----------------------------------------------


def test_chat_retry_that_changes_a_number_is_not_used():
    run, asked = chat(["sin marcadores", "Calor: 14 °C."])
    assert run("Calor: 40 °C.", "es") == "Calor: 40 °C."
    assert asked == ["Calor: {1}.", "Calor: 40 °C."]


def test_chat_retry_that_adds_a_marker_is_not_used():
    run, asked = chat(["sin marcadores", "Pagar 5. {5}"])
    assert "{5}" not in run("Pay 5.", "es")
    assert len(asked) == 2


@pytest.mark.parametrize(
    ("source", "retry", "expected"),
    [("Sale a las 10:30.", "Departs at 10.30.", "Departs at 10.30."),
     ("Viento desde las 19:00.", "Wind from 19.", "Wind from 19."),
     ("Зустріч 22.12.2026.", "Meeting on 2026-12-22.", "Meeting on 2026-12-22."),
     ("Сума 1 234 грн.", "Suma 1,234 UAH.", "Suma 1,234 UAH."),
     ("Sala 3, sin más números.", "Room 3, no more numbers.", "Room 3, no more numbers."),
]
)  # fmt: skip
def test_chat_retry_with_correct_numbers_is_used(source, retry, expected):
    run, asked = chat(["sin marcadores", retry])
    assert run(source, "en") == expected
    assert len(asked) == 2


def test_a_good_marked_answer_needs_no_retry():
    run, asked = chat(["Calor: {1}."])
    assert run("Calor: 40 °C.", "es") == "Calor: 40 °C."
    assert asked == ["Calor: {1}."]


# --- held-out: fresh texts, not used while writing the fix --------------------------------

HELD_OUT_BAD = [
    ("Chapters 3 and 8.", "Capítulos 8 y 3."),
    ("Train 512 leaves at 14:05.", "Tren 512 sale a las 14:50."),
    ("Frost down to -3 °C.", "Heladas de hasta 3 °C."),
    ("7 × 8 = 56", "7 × 8 = 65"),
    ("3,25 m", "2,35 m"),
    ("Due 2024-11-09.", "Vence el 2024-09-11."),
    ("Pages 12, 12 and 15.", "Páginas 12 y 15."),
    ("From 6 March to 9 March.", "Del 9 al 6 de marzo."),
    ("Floors 2 to 5, 30 flats.", "Plantas 5 a 2, 30 pisos."),
    ("Take 2 tablets, 3 times a day.", "Tome 3 comprimidos, 2 veces al día."),
]

HELD_OUT_GOOD = [
    ("The shop opens at 08:15.", "La tienda abre a las 08.15."),
    ("Open from 06:00.", "Abierto desde las 6."),
    ("Вартість 12 750 грн.", "Cost 12,750 UAH."),
    ("Вартість 12 750 грн.", "Coste 12.750 UAH."),
    ("Рахунок 3.402,10 €.", "Bill 3,402.10 €."),
    ("Подія 09.11.2024.", "Event on 2024-11-09."),
    ("Event on 2024-11-09.", "Evento el 9/11/2024."),
    ("Night -3 °C.", "Noche \u22123 °C."),
    ("Wait 10-15 minutes.", "Espere 10-15 minutos."),
    ("Route A-7 closed.", "Ruta A-7 cortada."),
    ("Version 4.2.1 released.", "Versión 4.2.1 publicada."),
    ("Good morning.", "Buenos días."),
    ("See {1} and {2} and {3}.", "Vea {3}, {1} y {2}."),
    ("Half a litre, 0,75 more.", "Medio litro, 0.75 más."),
]


@pytest.mark.parametrize(("source", "answer"), HELD_OUT_BAD)
def test_held_out_changed_numbers_are_refused(source, answer):
    assert not tm.numbers_kept(source, answer)


@pytest.mark.parametrize(("source", "answer"), HELD_OUT_GOOD)
def test_held_out_correct_translations_are_kept(source, answer):
    assert tm.numbers_kept(source, answer)


@pytest.mark.parametrize(
    ("source", "retry"),
    [("Train 512 leaves at 14:05.", "Tren 512 sale a las 14:50."),
     ("Frost down to -3 °C.", "Heladas de hasta 3 °C."),
     ("Take 2 tablets, 3 times a day.", "Tome 3 comprimidos, 2 veces al día.")],
)  # fmt: skip
def test_held_out_chat_retry_with_changed_numbers_is_not_used(source, retry):
    run, _ = chat(["sin marcadores", retry])
    assert run(source, "es") == source


@pytest.mark.parametrize(
    ("source", "retry"),
    [("The shop opens at 08:15.", "La tienda abre a las 08.15."),
     ("Вартість 12 750 грн.", "Cost 12,750 UAH."),
     ("Подія 09.11.2024.", "Event on 2024-11-09.")],
)  # fmt: skip
def test_held_out_chat_retry_with_correct_numbers_is_used(source, retry):
    run, _ = chat(["sin marcadores", retry])
    assert run(source, "es") == retry
