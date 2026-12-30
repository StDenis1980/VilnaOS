# SPDX-License-Identifier: GPL-3.0-or-later
"""Recipes for freelancers (issue #783): fixed steps, the local model only answers JSON."""

from __future__ import annotations

import json
from datetime import date

import pytest

from gloxi import freelance, tidy_flow
from gloxi.tools import FILES_TOOL, ToolOutcome

TODAY = date(2026, 12, 16)
ROOT = "/home/example/Documents"


def outcome(operation, status="done", result=None):
    return ToolOutcome(operation, None, status, status, "", "", result=result)


class Tools:
    roots = (freelance.Path(ROOT),)
    home = freelance.Path("/home/example")

    def __init__(self, results=None, denied=()):
        self.results = results or {}
        self.denied = denied
        self.calls: list[tuple[str, dict]] = []

    def function_for(self, tool, operation):
        return f"files_{operation}" if tool == FILES_TOOL else None

    def offered(self):
        return ("list", "search", "read", "create")

    def flow_ready(self, *names):
        return True

    def download_dir(self):
        return tidy_flow.download_dir(self.home)

    def _answer(self, operation, args):
        self.calls.append((operation, args))
        if operation in self.denied:
            return outcome(operation, "denied")
        return outcome(operation, result=self.results.get(operation, {}))

    def call(self, name, raw, *, user_turn):
        args = json.loads(raw)
        assert args.pop("reason")
        return self._answer(name.removeprefix("files_"), args)

    def call_flow(self, name, arguments, paths, reason, user_turn):
        assert reason and all(p.is_relative_to(ROOT) for p in paths)
        return self._answer(name, arguments)


def run(tools, text, *answers):
    asked: list[str] = []
    queue = list(answers)

    def complete(messages, schema):
        asked.append(messages[1]["content"])
        return json.dumps(queue.pop(0))

    flow = freelance.Freelance(tools, complete, today=TODAY, user_turn=1)
    return "".join(flow.run(text)), asked


@pytest.mark.parametrize(
    ("text", "recipe"),
    [
        ("Напиши нагадування про оплату для Acme", "letter"),
        ("Przygotuj przypomnienie o płatności dla Acme", "letter"),
        ("Збери квитанції за листопад для бухгалтера", "receipts"),
        ("Recoge las facturas de noviembre para el gestor", "receipts"),
        ("Перевір договір dohovir.docx на ризики", "flags"),
        ("Przetłumacz dwujęzycznie na angielski umowa.docx", "translate"),
        ("Яку ставку ми узгодили в договорі з Acme?", "archive"),
        # Left to the model or to the other recipes.
        ("Напиши відповідь на лист Марти, що я згоден", None),
        ("Додай у календар зустріч з бухгалтером про рахунки", None),
        ("Нагадай мені завтра подзвонити бухгалтеру", None),
        ("Як перевірити договір оренди?", None),
        ("Переклади слово дякую", None),
        ("Яка погода завтра?", None),
        ("", None),
        ("x" * 5000, None),
        ('перевір договір "' + "../" * 200 + 'x.docx"', None),
    ],
)
def test_which_recipe_a_message_starts(text, recipe):
    found = freelance.detect(Tools(), text)
    assert (found.recipe if found else None) == recipe


LISTING = {
    "entries": [
        {"name": "faktura-2026-11-03.pdf", "type": "file", "size": 10, "modified": "2026-12-01"},
        {"name": "Invoice 7.pdf", "type": "file", "size": 20, "modified": "2026-11-20"},
        {"name": "=receipt.pdf", "type": "file", "size": 5, "modified": "2026-11-02"},
        {"name": "receipt-2026-10-30.pdf", "type": "file", "size": 1, "modified": "2026-11-01"},
        {"name": "holiday.pdf", "type": "file", "size": 1, "modified": "2026-11-05"},
        {"name": "rachunek", "type": "folder", "size": 1, "modified": "2026-11-05"},
        {"name": "../invoice.pdf", "type": "file", "size": 1, "modified": "2026-11-05"},
    ]
}


def test_receipts_of_the_month_are_moved_and_listed():
    tools = Tools({"list": LISTING})
    said, asked = run(tools, "Збери квитанції за листопад для бухгалтера")
    assert asked == []  # no model: nothing to make up
    move = dict(tools.calls)["move"]
    assert [p.rsplit("/", 1)[1] for p in move["sources"]] == [
        "faktura-2026-11-03.pdf",
        "Invoice 7.pdf",
        "=receipt.pdf",
    ]
    assert all("/Бухгалтеру 2026-11/" in p for p in move["destinations"])
    table = dict(tools.calls)["create"]["text"]
    assert '"\'=receipt.pdf"' in table  # not a spreadsheet formula
    assert "1 PDF" in said  # holiday.pdf stays, and the person hears of it
    assert "Податкових" in said


def test_refused_move_writes_no_list():
    tools = Tools({"list": LISTING}, denied=("move",))
    said, _ = run(tools, "Збери квитанції за листопад для бухгалтера")
    assert "create" not in dict(tools.calls)
    assert "Нічого не перенесено." in said


def test_contract_points_show_the_paragraph_and_drop_what_was_made_up():
    contract = (
        "The contractor delivers a website with five pages to the client.\n"
        "The client pays 1200 EUR within 30 days of the invoice date.\n"
    )
    tools = Tools(
        {
            "search": {"matches": [{"path": f"{ROOT}/deal.docx"}]},
            "read_document": {"text": contract},
        }
    )
    answer = {"subject": 1, "payment": 2, "penalties": 99, "termination": 0, "rights": 0}
    said, _ = run(tools, "Check the contract deal.docx for risks", answer)
    assert "«The client pays 1200 EUR within 30 days" in said
    assert "[99]" not in said
    assert "not legal advice" in said


def test_pdf_contract_is_said_to_be_unreadable():
    tools = Tools()
    said, asked = run(tools, "Check the contract deal.pdf for risks")
    assert "cannot read PDF" in said
    assert not asked and not tools.calls


def test_translation_keeps_the_original_and_flags_a_lost_number():
    said, _ = run(
        Tools(),
        "Translate side by side into Spanish: We deliver on 5 January and you pay 1 500 EUR.",
        {"translation": "Entregamos el 5 de enero y usted paga 150 EUR."},
    )
    assert "> We deliver on 5 January" in said and "Entregamos" in said
    assert "Check the numbers" in said
    assert "small chat model" in said


def test_letter_is_a_draft_and_points_at_invented_figures():
    said, _ = run(
        Tools(),
        "Draft a letter to Acme about invoice 12",
        {"subject": "Invoice 12", "body": "Please pay 300 EUR for invoice 12."},
    )
    assert "nothing was sent" in said
    assert "not in your request: 300" in said


def test_archive_shows_the_best_excerpts_without_giving_them_to_the_model():
    tools = Tools(
        {
            "search_content": {
                "matches": [
                    {"path": f"{ROOT}/a.odt", "score": 1.0, "excerpt": "rate 40 EUR"},
                    {"path": f"{ROOT}/b.odt", "score": 2.0, "excerpt": "rate 55 EUR"},
                ],
                "skipped_pdf": 3,
            }
        }
    )
    said, asked = run(tools, "Which rate did we agree in the Acme contract?", {"query": "Acme"})
    assert said.index("b.odt") < said.index("a.odt")
    assert "(3)" in said
    assert asked == ["Which rate did we agree in the Acme contract?"]


def test_a_spanish_request_is_answered_in_spanish_whatever_the_interface():
    words = "Escribe un recordatorio de pago a Acme: factura 17, 450 EUR"
    assert freelance.request_language(words, "uk") == "es"


def test_a_letter_that_lost_the_amount_is_asked_again_and_said_so():
    lost = {"subject": "Invoice 17", "body": "Please pay [amount] for invoice 17."}
    said, asked = run(Tools(), "Draft a letter about invoice 17, 450 EUR", lost, lost)
    assert "must contain: 450" in asked[1]
    assert "missing in the letter: 450" in said


def test_a_payment_reminder_is_written_by_gloxi_from_the_facts_in_the_request():
    facts = {"client": "Acme", "invoice": "17", "amount": "450 EUR", "due": "1 March"}
    said, asked = run(Tools(), "Напиши нагадування про оплату: Acme, рахунок 17, 450 EUR", facts)
    assert len(asked) == 1
    assert "неоплачений рахунок № 17 на суму 450 EUR." in said
    assert "March" not in said  # the person did not write it


def test_common_traps_are_found_without_the_model():
    contract = [
        "The advance of 300 EUR is non-refundable.",
        "All rights pass to the client upon signature of this agreement.",
        "A penalty of 2% is charged for each day of delay.",
        "A penalty of 2% per day applies, up to a maximum of 10%.",
        "The client may terminate this agreement at any time.",
        "Payment is due within 90 days.",
        "The client pays within 30 days.",
    ]
    assert freelance.red_flags(contract) == [
        ("advance", 1),
        ("rights", 2),
        ("penalty", 3),
        ("any_time", 5),
        ("late_pay", 6),
    ]
    assert freelance.red_flags(["За прострочення оплати пеня 1% за кожен день."]) == []
    assert freelance.red_flags(["Аванс не повертається.", "Пеня 1% за кожен день."]) == [
        ("advance", 1),
        ("penalty", 2),
    ]


def test_the_translation_model_is_used_when_there_is_one():
    def complete(messages, schema):
        raise AssertionError("the chat model was asked")

    flow = freelance.Freelance(
        Tools(),
        complete,
        today=TODAY,
        user_turn=1,
        translator=lambda text, code: f"{code}: Pagan 5 dias.",
    )
    said = "".join(
        flow.run("Translate side by side into Spanish: We deliver the site and you pay in 5 days.")
    )
    assert "es: Pagan 5 dias." in said
    assert "small chat model" not in said
