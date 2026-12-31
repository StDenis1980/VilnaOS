# SPDX-License-Identifier: GPL-3.0-or-later
"""The sender, subject, total and due date of a bill are read by the program (#780)."""

from __future__ import annotations

import time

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
    got = _find(text)
    assert got and (got.total, got.due) == (total, due)


@pytest.mark.parametrize(
    "text, sender, subject",
    [
        ("ТОВ «Вигадана вода»\nРахунок за воду № 118", "ТОВ «Вигадана вода»", "Рахунок за воду"),
        # The one who pays is not the sender, and a label beats a title.
        (
            "Постачальник: КП «Світло», код 123\nПлатник:\nТОВ «Клієнт»\n"
            "Призначення платежу: електроенергія за грудень",
            "КП «Світло»",
            "електроенергія за грудень",
        ),
        ("Zmyślone Ciepło S.A.\nOpłata za ogrzewanie: 312,45 zł",
         "Zmyślone Ciepło S.A.", "Opłata za ogrzewanie"),
        # The number goes, what follows it stays (#799, KLX).
        ("Рахунок №4471 за електроенергію, листопад 2026", "",
         "Рахунок за електроенергію, листопад 2026"),
        ("Invoice for hosting No. 55/2026, December", "", "Invoice for hosting, December"),
        # Two companies and no label: not chosen between.
        ("Alpha Ltd\nBeta Ltd", "", ""),
        # A link from a stranger's document does not reach the answer.
        ("Supplier: see www.example.test\nConcepto: a@example.test", "", ""),
    ],
)  # fmt: skip
def test_who_and_what_for(text: str, sender: str, subject: str) -> None:
    got = _find(f"{text}\nTotal due: 10.00 EUR")
    assert got and (got.sender, got.subject) == (sender, subject)


# The layout of the common Ukrainian invoice, typed and scanned; invented names.
_INVOICE = """Отримувач  ТОВАРИСТВО З ОБМЕЖЕНОЮ ВІДПОВІДАЛЬНІСТЮ "ВИГАДАНА ФІРМА"
Банк отримувача  КРЕДИТ рах. №
АТ КБ "ВИГАДАНИЙ БАНК"  UA000000000000000000000000000
Рахунок на оплату № 5 від 15 січня 2027 р.
Постачальник{colon} ТОВАРИСТВО З ОБМЕЖЕНОЮ ВІДПОВІДАЛЬНІСТЮ "ВИГАДАНА ФІРМА"
Покупець:  АКЦІОНЕРНЕ ТОВАРИСТВО «ІНШИЙ ПОКУПЕЦЬ»
№  Товари (роботи, послуги)  Кількість  Ціна  Сума
{row}
Разом:  10 000,00
Всього із ПДВ: 12 000,00
Всього найменувань {count}, на суму 12 000,00 грн."""


@pytest.mark.parametrize(
    "colon, row, count, subject",
    [
        (":", "1  Супровід програми за грудень  1 послуга  10 000,00  10 000,00", 1,
         "Супровід програми за грудень"),
        ("", "1. |Налаштування сервера 1 послуга | 10 000,00 10 000,00\nта резервних копій", 1,
         "Налаштування сервера…"),
        (":", "1  Абонентська плата  1 Послуга  9 000,00  9 000,00\n2  Підтримка  1 1 000,00", 2,
         "Абонентська плата (+1)"),
        (":", "1  Послуги за 12 місяців 1 шт 10 000,00 10 000,00", 1, "Послуги за 12 місяців"),
    ],
)  # fmt: skip
def test_reads_a_ukrainian_invoice(colon: str, row: str, count: int, subject: str) -> None:
    got = _find(_INVOICE.format(colon=colon, row=row, count=count), "pdf")
    assert got == bill_block.Bill(
        "12 000,00 грн.",
        "",
        'ТОВАРИСТВО З ОБМЕЖЕНОЮ ВІДПОВІДАЛЬНІСТЮ "ВИГАДАНА ФІРМА"',
        subject,
    )
    # No due date on such an invoice: a plain request still gets the block alone.
    assert bill_block.plain_request("Поясни цей рахунок", got)


def test_a_sum_in_words_is_not_read_and_kopecks_are_kept() -> None:
    assert _find("Всього найменувань 1, на суму дванадцять тисяч грн. 00 коп.") is None
    got = _find("Разом до сплати: 27 000 грн. 50 коп.")
    assert got and got.total == "27 000 грн. 50 коп."


@pytest.mark.parametrize(
    "text, bill",
    [
        # A Spanish electricity bill, invented: "IMPORTE TOTAL" is the sum before tax.
        (
            "DATOS DE LA FACTURA DE ELECTRICIDAD\nIMPORTE FACTURA: 48,40 €\n"
            "Fecha de cargo: 3 de marzo de 2027\nRemite: LUZ INVENTADA S.A.U. Apartado Correos 1\n"
            "Entidad: BANCO INVENTADO, S.A.\nIMPORTE TOTAL 40,00",
            bill_block.Bill(
                "48,40 €", "3 de marzo de 2027", "LUZ INVENTADA S.A.U.", "FACTURA DE ELECTRICIDAD"
            ),
        ),
        # A telephone bill, invented: the items are in a table, the bank is not the sender.
        (
            "Fecha de vencimiento 03/03/2027 Total a pagar 30,00 €\n"
            "Nº Producto o servicio Cantidad Importe IVA (21%) Total\n"
            "1  Fibra de ejemplo 100Mb  1  24,79  5,21  30,00\nTotal factura: 30,00 €\n"
            "Banco: BANCO INVENTADO, S.A.\n"
            "RED INVENTADA, S.A.U. Domicilio Social en Calle Mayor, 1",
            bill_block.Bill(
                "30,00 €", "03/03/2027", "RED INVENTADA, S.A.U.", "Fibra de ejemplo 100Mb"
            ),
        ),
    ],
)  # fmt: skip
def test_reads_spanish_bills(text: str, bill: bill_block.Bill) -> None:
    assert _find(text, "pdf") == bill


def test_the_loose_words_do_not_settle_a_disagreement() -> None:
    got = _find(
        "Total a pagar: 30,00 €\nTotal factura: 48,40 €\nIMPORTE TOTAL 40,00\n"
        "Vencimiento 03/03/2027"
    )
    assert got and got.total == ""


def test_a_scan_that_loses_the_total_line_shows_no_sum_before_tax() -> None:
    # Invented: OCR broke "IMPORTE FACTURA", so only the sum before tax is labelled.
    text = "IMP0RTE FACTVRA 48,40 €\nIMPORTE TOTAL 40,00\nIVA 21% 8,40\nVencimiento 03/03/2027"
    got = _find(text)
    assert got and got.total == ""
    alone = _find("IMPORTE TOTAL 40,00 €\nLectura actual 1234,00")
    assert alone and alone.total == "40,00 €"


def test_the_block_says_how_many_pages_were_not_read() -> None:
    bill = bill_block.find({"format": "pdf", "text": "Total due: 10.00 EUR", "unread_pages": 2})
    assert bill and "pages not read: 2" in bill_block.block([bill], "en")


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
    assert "460,80 грн" in said and "Звірте" in said and "строк оплати: не визначено" in said
    assert "від кого: не визначено" in said
    assert bill_block.block([], "uk") == ""


@pytest.mark.parametrize(
    "text, alone",
    [
        ("Прочитай файл «/home/u/Documents/bill.jpg» і коротко скажи, про що він.", True),
        ("Поясни цей рахунок з файлу bill.pdf: за що, скільки платити і до коли.", True),
        ("Поясни цей рахунок bill.jpg, чи є тут пеня?", False),
        ("Прочитай bill.jpg і перепиши суму прописом", False),
    ],
)
def test_only_a_plain_request_to_explain_is_answered_by_the_block_alone(
    text: str, alone: bool
) -> None:
    assert bill_block.plain_request(text, bill_block.Bill("1,00 грн", "15.01.2027")) is alone


@pytest.mark.parametrize(
    "question, only_block",
    [("Поясни цей рахунок bill.jpg", True), ("Чи є в bill.jpg пеня?", False)],
)
def test_conversation_shows_the_programs_figures(question: str, only_block: bool) -> None:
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
    said = ask(conv, question)
    assert "460,80 грн" in said and "15.01.2027" in said
    assert conv.history[-1]["content"] == said
    if only_block:
        # In Ukrainian "explain this bill" gets the program's lines and no model text.
        assert said.startswith("Програма знайшла") and len(server.requests) == 1
    else:
        assert said.startswith("Це рахунок за воду.\n\n")
        # The model is asked for a short explanation, outside the document's text.
        sent = server.requests[1]["messages"][-1]["content"]
        assert sent.endswith(bill_block.ASK_SHORT)


def test_a_blurred_photo_is_said_under_the_figures() -> None:
    found = {"format": "image", "text": "Total due: 10.00 EUR", "unclear": True}
    bill = bill_block.find(found)
    assert bill is not None and bill_block.UNCLEAR["uk"] in bill_block.block([bill], "uk")
    assert set(bill_block.UNCLEAR) == set(bill_block.UNREAD)


@pytest.mark.parametrize(
    "text",
    [
        "один два три чотири п'ять шість сім вісім\n" * 500,
        "1 " * 10_000,
        "brutto " * 3_000,
        "x" + " " * 20_000 + "y",
    ],
    ids=["words", "digits", "repeated", "gap"],
)
def test_a_large_document_is_read_quickly(text: str) -> None:
    start = time.process_time()
    bill_block.from_text(text)
    assert time.process_time() - start < 10
