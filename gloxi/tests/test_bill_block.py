# SPDX-License-Identifier: GPL-3.0-or-later
"""The total and due date of a bill are read by the program (#780)."""

from __future__ import annotations

import pytest

from gloxi import bill_block


def _find(text: str, fmt: str = "image") -> bill_block.Bill | None:
    return bill_block.find({"format": fmt, "text": text})


@pytest.mark.parametrize(
    "text, total, due",
    [
        # As Tesseract read the invented bills on KLX, 22.12.2026.
        (
            "Спожито 12 м? по 38,40 грн\nПДВ 2096\nРазом до сплати: 460,80 грн\n"
            "Сплатити до 15.01.2027",
            "460,80 грн",
            "15.01.2027",
        ),
        (
            "Término de energía: 42,15 €\nIVA (21 %): 8,85 €\nTotal a pagar: 51,00 €\n"
            "Fecha límite de pago: 15/01/2027",
            "51,00 €",
            "15/01/2027",
        ),
        ("Monthly fee 29.99 EUR\nTotal due: EUR 1,029.99\nPay by 2027-01-20",
         "EUR 1,029.99", "2027-01-20"),
        ("Do zapłaty:\n312,45 zł\nTermin płatności: 10 stycznia 2027",
         "312,45 zł", "10 stycznia 2027"),
    ],
)  # fmt: skip
def test_reads_the_lines_that_say_so(text: str, total: str, due: str) -> None:
    assert _find(text) == bill_block.Bill(total, due)


def test_two_different_totals_are_not_chosen_between() -> None:
    got = _find("Total due: 10.00 EUR\nTotal due: 12.00 EUR\nPay by 2027-01-20")
    assert got == bill_block.Bill("", "2027-01-20")


@pytest.mark.parametrize(
    "result",
    [
        {"format": "image", "text": "Invoice 2026/118\nDear customer, thank you.\n51,00 €"},
        {"format": "pdf", "text": "Amount due: see page 2, 20% discount"},
        # A plain text file is not a document.
        {"text": "Total due: 29.99 EUR"},
        "Total due: 29.99 EUR",
    ],
)
def test_nothing_is_guessed(result: object) -> None:
    assert bill_block.find(result) is None


def test_the_block_is_in_the_persons_language_and_asks_to_check() -> None:
    said = bill_block.block([bill_block.Bill("460,80 грн", "")], "uk")
    assert "460,80 грн" in said and "Звірте" in said and "строк оплати" not in said
    assert bill_block.block([], "uk") == ""


def test_conversation_shows_the_programs_figures_after_a_short_answer() -> None:
    pytest.importorskip("sandro")
    from fake_server import ScriptedLlamaServer
    from helpers import ask
    from test_tools import Connector, FakeSandro, args, conversation, tools

    sandro = FakeSandro(
        {
            "action_id": "a1",
            "decision": "allowed",
            "code": "allowed",
            "level": "R1",
            "message": "allowed",
            "result": {
                "path": "/home/u/Documents/bill.jpg",
                "format": "image",
                "truncated": False,
                "text": "Разом до сплати: 460,80 грн\nСплатити до 15.01.2027",
            },
        }
    )
    server = ScriptedLlamaServer(
        [("files_read", args(path="/home/u/Documents/bill.jpg", reason="r"))],
        "Це рахунок за воду.",
    )
    conv = conversation(server, tools(Connector(sandro)))
    said = ask(conv, "Поясни цей рахунок bill.jpg")
    assert said.startswith("Це рахунок за воду.\n\n")
    assert "460,80 грн" in said and "15.01.2027" in said
    # The model is asked for a short explanation, outside the document's text.
    sent = server.requests[1]["messages"][-1]["content"]
    assert sent.endswith(bill_block.ASK_SHORT)
    assert conv.history[-1]["content"] == said
