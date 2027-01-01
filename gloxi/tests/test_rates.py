# SPDX-License-Identifier: GPL-3.0-or-later
"""Currency questions: read by rules, answered with the tool's figures (mcp/rates)."""

from __future__ import annotations

import pytest
from fake_server import ScriptedLlamaServer
from helpers import ask
from test_tools import Connector, FakeSandro, args, conversation

from gloxi import lite_refusal, rates
from gloxi.bench.mail_scenario import vilna_programs
from gloxi.tools import RATES_TOOL, FileTools, ToolOutcome, rates_enabled


@pytest.mark.parametrize(
    ("text", "call"),
    [
        ("100 USD to EUR", ("100", "USD", "EUR")),
        ("€50 в грн?", ("50", "EUR", "UAH")),
        ("Скільки буде 1 000 гривень в євро?", ("1000", "UAH", "EUR")),
        ("скільки євро в 100 доларах", ("100", "USD", "EUR")),
        ("how many zlotys is 20 pounds", ("20", "GBP", "PLN")),
        ("¿Cuánto son 1.500 dólares en euros?", ("1500", "USD", "EUR")),
        ("convert 1,500 dollars to euros", ("1500", "USD", "EUR")),
        ("1,5 долара в гривні", ("1.5", "USD", "UAH")),
        ("1.234,56 eur -> usd", ("1234.56", "EUR", "USD")),
        ("300 euro w złotych", ("300", "EUR", "PLN")),
        # No sum: the rate of one unit (the model made a number up for these).
        ("¿Cuál es el tipo de cambio del dólar al euro hoy?", ("1", "USD", "EUR")),
        ("Jaki jest dzisiaj kurs dolara w złotych?", ("1", "USD", "PLN")),
        ("Який сьогодні курс долара до гривні?", ("1", "USD", "UAH")),
        ("What is the exchange rate of the dollar to the euro today?", ("1", "USD", "EUR")),
    ],
)
def test_a_message_that_is_only_a_currency_question_is_read(text, call):
    assert rates.parse(text) == call


@pytest.mark.parametrize(
    "text",
    [
        "1,500 usd to eur",  # 1.5 or 1500: nobody's words say which
        "10 pounds in kg",
        "10 km to mi",
        "100 australian dollars in euros",
        "100 pesos in euros",
        "чи варто міняти 100 доларів в євро",
        "100 usd to usd",
        "I sent 100 usd to eur account",
        "скільки це в євро",
        "the exchange rate of the euro to history",
        "який курс обрати в університеті",
        "1" * 200 + " usd to eur",
    ],
)
def test_anything_else_is_left_to_the_model(text):
    assert rates.parse(text) is None


RESULT = {
    "available": True,
    "amount": "1500",
    "from_currency": "USD",
    "to_currency": "PLN",
    "result": "6000.00",
    "source": "ecb",
    "date": "2026-12-24",
    "rates": [
        {"currency": "USD", "base": "EUR", "rate": "1.25"},
        {"currency": "PLN", "base": "EUR", "rate": "5"},
    ],
    "saved": False,
    "old": False,
}


def test_the_answer_names_the_date_and_the_source_of_the_figures():
    said = rates.say("done", RESULT, "en")
    assert said.startswith("1,500 USD ≈ 6,000.00 PLN")
    assert "European Central Bank for 2026-12-24" in said
    assert "1 EUR = 1.25 USD; 1 EUR = 5 PLN" in said
    assert "calculated" in said and "saved" not in said


def test_a_saved_old_rate_is_said_to_be_one():
    said = rates.say("done", RESULT | {"saved": True, "old": True}, "en")
    assert "saved earlier" in said and "more than 4 days old" in said


def test_the_hryvnia_rate_reads_as_the_nbu_publishes_it():
    nbu = RESULT | {
        "source": "nbu",
        "to_currency": "UAH",
        "rates": [{"currency": "USD", "base": "UAH", "rate": "40.5"}],
    }
    said = rates.say("done", nbu, "en")
    assert "National Bank of Ukraine" in said and "1 USD = 40.5 UAH" in said
    assert "calculated" not in said


@pytest.mark.parametrize(
    ("status", "result"),
    [
        ("denied", None),
        ("error", None),
        ("done", {"available": False, "reason": "no_data", "source": "ecb"}),
        ("done", {"available": False, "reason": "unknown_currency", "currency": "KZT",
                  "source": "ecb"}),
        ("done", RESULT | {"result": "about six thousand"}),
        ("done", RESULT | {"source": "a blog"}),
        ("done", {"preview": "{", "truncated": True}),
    ],
)  # fmt: skip
def test_without_a_checked_figure_no_number_is_given(status, result):
    said = rates.say(status, result, "en")
    assert "≈" not in said and ("no number" in said or "no rate" in said)


def test_the_flag_is_off_by_default():
    assert rates_enabled({}) is False
    assert rates_enabled({"GLOXI_RATES": "1"}) is True


# -- in a conversation -------------------------------------------------------


@pytest.fixture
def sandro(monkeypatch):
    """Sandro listing Vilna's programs, answering every call with ``RESULT``."""
    pytest.importorskip("sandro")
    monkeypatch.setenv("GLOXI_RATES", "1")
    answer = {
        "action_id": "a1",
        "decision": "allowed",
        "code": "allowed",
        "level": "R3",
        "message": "allowed",
        "result": RESULT,
    }
    listed = FakeSandro.LISTED + vilna_programs({RATES_TOOL})
    return FakeSandro(answer, listed=listed)


def _conversation(sandro, *turns, network="ask"):
    server = ScriptedLlamaServer(*turns)
    conv = conversation(server, FileTools(Connector(sandro), []))
    conv.network_live_data = network
    conv.live_data = "honest"
    return conv, server


def test_a_plain_question_is_answered_without_the_model(sandro):
    conv, server = _conversation(sandro)
    said = ask(conv, "1500 usd to pln")
    assert "6,000.00 PLN" in said or "6\u00a0000,00 PLN" in said
    assert sandro.calls[0]["tool"] == RATES_TOOL
    assert sandro.calls[0]["arguments"] == {
        "amount": "1500",
        "from_currency": "USD",
        "to_currency": "PLN",
    }
    assert not server.requests


@pytest.mark.parametrize(
    ("text", "said"),
    [("€1500 in pln", "uk"), ("1500 usd to pln", "uk"), ("1500 dollars to euros", "en")],
)
def test_codes_and_signs_alone_are_answered_in_the_interface_language(sandro, text, said):
    conv, _server = _conversation(sandro)
    conv.ui_lang = "uk"
    assert ask(conv, text) == rates.say("done", RESULT, said)


def test_when_the_model_calls_the_function_the_program_writes_the_answer(sandro):
    arguments = args(amount="1500", from_currency="USD", to_currency="PLN")
    conv, server = _conversation(sandro, [("rates_exchange_rate", arguments)], "about 7000")
    said = ask(conv, "What is my budget of 1500 dollars worth in Polish money, at the rate?")
    assert "PLN" in said and "7000" not in said
    assert len(server.requests) == 1


def test_with_live_data_off_nothing_is_fetched_and_no_number_is_given(sandro):
    conv, server = _conversation(sandro, network="never")
    said = ask(conv, "1500 usd to pln")
    assert "≈" not in said and not sandro.calls and not server.requests


def test_with_the_flag_off_the_question_goes_on_as_before(sandro, monkeypatch):
    monkeypatch.setenv("GLOXI_RATES", "0")
    conv, server = _conversation(sandro, "the model")
    ask(conv, "1500 usd to pln")
    assert not sandro.calls


@pytest.mark.parametrize(
    ("text", "call", "example"),
    [
        # Measured on the laptop: zlotys asked, hryvnias converted, 3 of 3.
        (
            "Я їду до Польщі, скільки злотих дадуть за 300 євро?",
            ("EUR", "UAH"),
            "300 EUR → PLN",
        ),
        ("скільки злотих дадуть за 300 баксів", ("USD", "UAH"), "300 USD → PLN"),
        # Measured: crowns not read, the model called PLN to PLN and then said 420 = 420.
        ("Obiad w Pradze kosztował 420 koron, ile to złotych?", ("PLN", "PLN"), "420 CZK → PLN"),
        # Review of #941: the same currency twice and none named raised IndexError.
        ("а 50?", ("PLN", "PLN"), "100 EUR → PLN"),
        ("420 koron", ("XXX", "XXX"), "100 EUR → PLN"),
        ("wie viel Franken sind das?", ("USD", "EUR"), "100 EUR → PLN"),
        ("I have 50 GBP, what is that in dollars", ("GBP", "EUR"), "50 GBP → USD"),
    ],
)
def test_a_call_in_another_currency_than_the_message_is_asked_about(text, call, example):
    arguments = args(amount=example.split()[0], from_currency=call[0], to_currency=call[1])
    if example == "100 EUR → PLN":
        arguments = args(amount="5", from_currency=call[0], to_currency=call[1])
    assert rates.doubt(text, arguments) == example


@pytest.mark.parametrize(
    ("text", "call"),
    [
        ("Я їду до Польщі, скільки злотих дадуть за 300 євро?", ("EUR", "PLN")),
        ("how much is that $1,500 in Ukrainian money, uah", ("USD", "UAH")),
        ("I want to try to change 100 Canadian dollars into euros", ("CAD", "EUR")),
        ("скільки це буде за 300 євро?", ("EUR", "UAH")),
        ("а якщо їх 200?", ("EUR", "PLN")),
        ("100 євро в долари і злоті", ("EUR", "USD")),
        ("300 norweskich koron, ile to euro?", ("NOK", "EUR")),
    ],
)
def test_a_call_that_fits_the_message_runs(text, call):
    arguments = args(amount="100", from_currency=call[0], to_currency=call[1])
    assert rates.doubt(text, arguments) is None


def test_a_doubtful_call_of_the_model_runs_nothing_and_asks_again(sandro):
    arguments = args(amount="300", from_currency="EUR", to_currency="UAH")
    conv, _server = _conversation(sandro, [("rates_exchange_rate", arguments)], "about 14000")
    said = ask(conv, "Я їду до Польщі, скільки злотих дадуть за 300 євро?")
    assert said == rates.ask_again("300 EUR → PLN", "uk")
    assert not sandro.calls
    assert rates.parse("300 EUR → PLN") == ("300", "EUR", "PLN")


@pytest.mark.parametrize(
    "text", ["1500 usd to pln", "What are 1500 dollars worth in Polish money?"]
)
def test_a_level_refusal_is_said_as_sandros(sandro, monkeypatch, text):
    arguments = args(amount="1500", from_currency="USD", to_currency="PLN")
    conv, _server = _conversation(sandro, [("rates_exchange_rate", arguments)], "you said no")
    refused = ToolOutcome("exchange_rate", None, "denied", "denied_level", "", "{}")
    monkeypatch.setattr(conv.tools, "call", lambda *a, **k: refused)
    assert ask(conv, text) == lite_refusal.say("en")
