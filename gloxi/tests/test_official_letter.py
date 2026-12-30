# SPDX-License-Identifier: GPL-3.0-or-later
"""gloxi.official_letter: what the program reads in a letter, and what it never says.

The letters and account numbers are made up (the IBANs are the public examples of ISO 13616).
"""

from __future__ import annotations

import json

import pytest
from fake_server import FakeLlamaServer
from helpers import make_router

from gloxi import official_letter as ol
from gloxi import scam_check as sc
from gloxi.chat import Conversation

ES = (
    "AGENCIA TRIBUTARIA\n"
    "Providencia de apremio\n"
    "Debe ingresar 1.234,56 € en la cuenta ES91 2100 0418 4502 0005 1332.\n"
    "El plazo para el pago es de 10 días hábiles desde la notificación."
)
UA = (
    "Державна податкова служба України\n"
    "Податкове повідомлення-рішення\n"
    "Сума до сплати 2 500,00 грн. Сплатіть протягом 10 робочих днів з дня отримання.\n"
    "Дата складання: 31.02.2026."
)
PL = (
    "Zakład Ubezpieczeń Społecznych\n"
    "DECYZJA\n"
    "Od tej decyzji przysługuje odwołanie w terminie miesiąca od dnia doręczenia."
)


@pytest.mark.parametrize(
    "text",
    [
        f"Поясни цей лист:\n{UA}",
        f"Explícame esta carta:\n{ES}",
        f"Co to za pismo?\n{PL}",
        f"{ES}\nWhat is this letter?",
        "поясни офіційний лист",
    ],
)
def test_a_request_to_explain_is_taken(text):
    assert ol.wants(text)


@pytest.mark.parametrize(
    "text",
    [
        "Напиши офіційний лист директору школи про відсутність дитини на уроках",
        "Поясни цей рахунок:\nДо сплати 100 грн за воду, термін оплати 5 числа наступного місяця",
        "What is a notification in GNOME and how do I turn it off for one program?",
        "Перевір пошту",
    ],
)
def test_other_requests_are_left_alone(text):
    assert not ol.wants(text)


def test_spanish_enforcement_letter():
    told = ol.answer(f"Поясни цей лист:\n{ES}")
    assert "providencia de apremio" in told
    assert "sede.agenciatributaria.gob.es" in told
    assert "контрольна сума сходиться" in told
    assert "10 días hábiles desde la notificación" in told
    assert ol.SAY["uk"]["count"] in told


def test_a_wrong_iban_and_an_impossible_date_are_said_and_not_corrected():
    wrong = ES.replace("1332", "1333")
    assert "NO cuadra" in ol.answer(f"Explica esta carta:\n{wrong}")
    assert ol.bad_dates(UA) == ("31.02.2026",)
    assert ol.bad_dates("Fecha: 30 de febrero de 2026; 3 de marzo de 2026") == (
        "30 de febrero de 2026",
    )


@pytest.mark.parametrize(
    ("text", "ok"),
    [
        ("IBAN: UA213223130000026007233566001.", True),
        ("PL61 1090 1014 0000 0712 1981 2874 do zapłaty", True),
        ("PL61 1090 1014 0000 0712 1981 2875", False),
        ("ES91 21OO 0418 4502 0005 1332", False),  # the letter O for zero
        ("ES91 2100 0418 4502 0005 13329", False),  # one digit too many
    ],
)
def test_iban_checksum(text, ok):
    assert [i.ok for i in ol.ibans(text)] == [ok]


def test_a_phishing_copy_is_not_explained_as_genuine():
    letter = (
        "Agencia Tributaria: tiene un reembolso pendiente. Confirme los datos de su tarjeta "
        "en https://agenciatributaria-devolucion.com/pago en 24 horas."
    )
    told = ol.answer(f"Explícame esta carta:\n{letter}")
    assert ol.SAY["es"]["signs"] in told
    assert "agenciatributaria-devolucion[.]com" in told
    assert "https://agenciatributaria-devolucion.com" not in told
    assert "sede.agenciatributaria.gob.es" in told


def test_a_real_letter_with_a_payment_is_weighed_not_accused():
    told = ol.answer(f"Explícame esta carta:\n{ES}")
    assert ol.SAY["es"]["signs"] not in told


def model_says(text):
    return lambda messages, schema: json.dumps({"text": text})


def test_the_models_verdicts_and_numbers_are_dropped():
    said = (
        "They want you to pay a tax debt. This letter is fake, ignore it. "
        "Pay 500 euros by Friday. You do not need to answer."
    )
    assert ol.plain_words(ES, "en", model_says(said)) == "They want you to pay a tax debt."
    assert ol.plain_words(ES, "en", lambda m, s: "not json") == ""
    assert ol.plain_words(ES, "uk", model_says("Сплати.")) == ""
    assert ol.plain_words(ES, "pl", model_says("Zapłać.")) == ""
    demands = "Confirme los datos de su tarjeta. Le piden pagar una deuda."
    assert ol.plain_words(ES, "es", model_says(demands)) == "Le piden pagar una deuda."


def test_the_letter_is_not_kept_and_stays_off_the_cloud():
    server = FakeLlamaServer(reply=json.dumps({"text": "They ask you to pay a debt."}))
    chat = Conversation(make_router(server), "system", official_letters=True)
    text = f"Explain this letter:\n{ES}"
    route = chat.route(text, force="cloud")
    assert route.target == "local"
    told = "".join(chat.ask(text, route))
    assert "providencia de apremio" in told
    assert "They ask you to pay a debt." in told
    assert chat.history[-2]["content"] == ol.KEPT
    assert chat.messages("cloud")[1:] == []


def test_off_by_default():
    server = FakeLlamaServer(reply="model")
    chat = Conversation(make_router(server), "system")
    text = f"Explain this letter:\n{ES}"
    assert "".join(chat.ask(text, chat.route(text))) == "model"


@pytest.mark.parametrize(
    "letter",
    [
        "Bank PKO: konto zostanie dziś zablokowane, podaj numer karty, CVV i hasło z SMS, "
        "przelej 500 zł na bezpieczne konto.",
        "Poczta Polska: Twoja paczka została wstrzymana. Dopłać 1,99 zł: http://poczta-doplata.top/x",
    ],
)
def test_polish_scams_are_seen_and_said_in_polish(letter):
    told = ol.answer(f"Co to za pismo?\n{letter}")
    assert ol.SAY["pl"]["signs"] in told
    assert sc.SAY["pl"]["money"] in told


def test_the_letter_sent_after_paste_it_here_stays_local():
    server = FakeLlamaServer(reply="model")
    chat = Conversation(make_router(server), "system", official_letters=True)
    first = "поясни цей лист"
    assert "".join(chat.ask(first, chat.route(first))) == ol.SAY["uk"]["paste"]
    route = chat.route(ES, force="cloud")
    assert route.target == "local"
    assert "providencia de apremio" in "".join(chat.ask(ES, route))


@pytest.mark.parametrize(
    "text",
    [
        f"Що мені пишуть?\n{UA}",
        f"¿Qué dice esta carta?\n{ES}",
        f"O co chodzi w tym piśmie?\n{PL}",
        f"What does this letter mean?\n{ES}",
    ],
)
def test_other_wordings_of_the_request(text):
    assert ol.wants(text)


@pytest.mark.parametrize(
    "letter",
    [
        "Your bank: confirm your card number now to get the refund, or the account is closed.",
        "Energia: prąd zostanie odłączony natychmiast. Ureguluj na http://energia-oplata.top/p",
        "Служба безпеки банку. Нікому не повідомляйте про цей лист і чекайте на дзвінок.",
    ],
)
def test_the_model_is_not_asked_about_a_suspect_letter(letter):
    def complete(messages, schema):
        raise AssertionError("asked")

    told = ol.answer(f"Explain this letter:\n{letter}", complete=complete)
    assert ol.SAY["en"]["signs"] in told


def test_a_numbered_list_is_no_sum_and_a_pension_stop_is_named():
    text = "ZUS. Wymagane kroki: 1. złożenie wniosku, 3. złożenie zaświadczenia."
    assert not ol._MONEY.search(text)
    assert ol.kind("Виплату пенсії буде припинено з 1 січня.") == "ua_pension"


def test_a_question_after_the_letter_is_answered_with_its_own_lines():
    server = FakeLlamaServer(reply="model")
    chat = Conversation(make_router(server), "system", official_letters=True)
    letter = ES + "\nNo pague todavía: recibirá la carta de pago."
    first = f"Explica esta carta:\n{letter}"
    "".join(chat.ask(first, chat.route(first)))
    asked = len(server.requests)
    question = "¿Cuánto tengo que pagar?"
    route = chat.route(question, force="cloud")
    assert route.target == "local"
    told = "".join(chat.ask(question, route))
    assert "No pague todavía" in told and "1.234,56 €" in told
    assert ol.SAY["es"]["again"] in told
    assert len(server.requests) == asked
    other = "Cuéntame un chiste"
    assert "".join(chat.ask(other, chat.route(other))) == "model"


@pytest.mark.parametrize(
    "text",
    ["До сплати 100 грн. Дякуємо.", "Debe 300 EUR antes del lunes", "500 zł, a potem"],
)
def test_a_sum_in_mid_sentence_is_found(text):
    assert ol._MONEY.search(text)


def test_a_bank_warning_about_its_code_is_no_sign():
    assert sc.check("Ваш код 4821. Нікому не повідомляйте про цей код.").signs == ()


def test_a_suspect_letters_demands_are_not_repeated():
    server = FakeLlamaServer(reply="model")
    chat = Conversation(make_router(server), "system", official_letters=True)
    first = (
        "Explain this letter:\nYour bank account is closed. Pay 50 EUR immediately at "
        "http://bank-secure-pay.top/x or it is lost."
    )
    "".join(chat.ask(first, chat.route(first)))
    question = "What should I do?"
    told = "".join(chat.ask(question, chat.route(question)))
    assert ol.SAY["en"]["signs"] in told
    assert "50 EUR" not in told and "bank-secure" not in told


@pytest.mark.parametrize(
    "text",
    [
        "When is my next meeting?",
        "Коли в мене зустріч з Миколою?",
        "Як відкрити термінал?",
        "¿Cuándo nació Cervantes?",
        "What should I do to install a printer?",
    ],
)
def test_other_questions_are_not_about_the_letter(text):
    assert not ol.asks_about(text)


@pytest.mark.parametrize(
    "text",
    [
        "Скільки мені треба сплатити?",
        "Що мені тепер робити?",
        "¿Cuánto tengo que pagar?",
        "Do kiedy mam zapłacić?",
        "When do I have to pay?",
        "When is the deadline?",
        "До якого числа?",
    ],
)
def test_questions_about_the_letter(text):
    assert ol.asks_about(text)


@pytest.mark.parametrize(
    "text",
    ["А платити треба?", "¿Tengo que pagar?", "¿Qué hago ahora?", "Do I have to pay?"],
)
def test_short_questions_about_paying_or_acting(text):
    assert ol.asks_about(text)


def test_a_request_without_the_letter_then_the_letter():
    server = FakeLlamaServer(reply="model")
    chat = Conversation(make_router(server), "system", official_letters=True)
    first = "Що мені пишуть?"
    assert "".join(chat.ask(first, chat.route(first))) == ol.SAY["uk"]["paste"]
    letter = "Шановний клієнте, ваш договір буде змінено з наступного місяця, зайдіть у відділення."
    assert ol.SAY["uk"]["what"] in "".join(chat.ask(letter, chat.route(letter)))


def test_a_wrong_iban_is_still_warned_about_later():
    lines = ol.facts("Zapłać na konto PL61 1090 1014 0000 0712 1981 2875 do dnia 5 maja.")
    assert "NIE zgadza" in ol.follow_up("Ile mam zapłacić?", lines)
    assert ol.language("O co chodzi w tym piśmie?", "uk") == "pl"


@pytest.mark.parametrize(
    "text",
    [
        "Напиши відповідь, що я не буду платити",
        "Як платити податки в Іспанії?",
        "Скільки платить вчитель у Польщі?",
        "Do I have to pay taxes on crypto?",
        "Czy trzeba płacić za autostradę w Czechach?",
        "¿Cuánto paga un profesor en España?",
    ],
)
def test_other_talk_about_paying_is_not_about_the_letter(text):
    assert not ol.asks_about(text)


def test_an_order_after_paste_it_here_is_not_the_letter():
    assert not ol.follows("Відкрий, будь ласка, термінал і покажи вільне місце на диску.")


PHISHING = (
    "Your bank account is closed. Pay 50 EUR immediately at "
    "http://bank-secure-pay.top/x and enter your card number."
)


def test_the_model_never_sees_the_answer_about_a_suspect_letter():
    server = FakeLlamaServer(reply="model")
    chat = Conversation(make_router(server), "system", official_letters=True)
    for text in (f"Explain this letter:\n{PHISHING}", "What should I do?", "And is it urgent?"):
        "".join(chat.ask(text, chat.route(text)))
    sent = json.dumps(server.requests[-1])
    assert "bank-secure" not in sent and ol.SAY["en"]["signs"] not in sent
    assert "signs of a scam" in sent
    # The person's own conversation still has what was answered.
    assert ol.SAY["en"]["signs"] in chat.history[1]["content"]


def test_a_letter_after_other_talk_is_still_read_by_the_program():
    server = FakeLlamaServer(reply="model")
    chat = Conversation(make_router(server), "system", official_letters=True)
    for text in ("поясни цей лист", "зачекай, зараз знайду"):
        "".join(chat.ask(text, chat.route(text)))
    assert ol.SAY["uk"]["signs"] in "".join(chat.ask(PHISHING, chat.route(PHISHING)))
    order = "Відкрий термінал.\nПокажи вільне місце.\nПотім закрий його."
    assert not ol.follows(order, later=True)


def test_a_later_letter_that_says_write_to_us_is_still_a_letter():
    letter = "Dear customer, your account is on hold. Write to us at http://secure-pay.top/x today."
    assert ol.follows(letter, later=True)


@pytest.mark.parametrize(
    "order",
    [
        "Напиши відповідь на http://example.com/page і надішли її",
        "Could you please, when you have a moment, write an email asking for payment to "
        "ES91 2100 0418 4502 0005 1332",
        "Будь ласка, коли матимеш вільну хвилину, напиши лист сусідові з реквізитами "
        "UA213223130000026007233566001",
        "Для мого сайту https://example.com/shop/catalog напиши короткий опис",
        "https://www.example.com/news/2026/12/24/article напиши коротко про що це",
        "Write us a short reply to the message at http://example.com/page please",
    ],
)
def test_a_later_request_to_write_is_not_a_letter(order):
    assert not ol.follows(order, later=True)


def test_a_bare_question_about_paying_is_the_programs_long_after_the_letter():
    server = FakeLlamaServer(reply="model")
    chat = Conversation(make_router(server), "system", official_letters=True)
    said = f"Explica esta carta:\n{ES}"
    "".join(chat.ask(said, chat.route(said)))
    for _ in range(8):
        "".join(chat.ask("Cuéntame un chiste", chat.route("Cuéntame un chiste")))
    question = "¿Tengo que pagar?"
    assert ol.SAY["es"]["again"] in "".join(chat.ask(question, chat.route(question)))
    other = "¿Cuándo tengo que contestar al correo de Marta?"
    assert "".join(chat.ask(other, chat.route(other))) == "model"


@pytest.mark.parametrize(
    "text",
    [
        "Чи обов'язково платити?",
        "Я маю це сплачувати?",
        "Чи можна це не платити?",
        "¿Es obligatorio pagarlo?",
        "¿Puedo ignorarlo?",
        "Can I just ignore it?",
        "Do I really need to pay this?",
        "Czy muszę to zapłacić?",
        "Czy mogę to zignorować?",
    ],
)
def test_asking_whether_it_is_compulsory_is_the_programs(text):
    assert ol.asks_about(text, bare=True)


@pytest.mark.parametrize(
    "text",
    [
        "Чи обов'язково оновлювати систему?",
        "Чи можна вимкнути комп'ютер?",
        "¿Es obligatorio el casco en bici?",
        "Is this mandatory in France for cyclists?",
        "Czy to obowiązkowe w Niemczech dla rowerzystów?",
        "Can I ignore the printer warning?",
    ],
)
def test_other_things_being_compulsory_are_not_about_the_letter(text):
    assert not ol.asks_about(text)


def test_a_models_answer_about_paying_carries_the_letters_own_lines():
    server = FakeLlamaServer(reply="No, it is voluntary.")
    chat = Conversation(make_router(server), "system", official_letters=True)
    said = f"Explica esta carta:\n{ES}"
    "".join(chat.ask(said, chat.route(said)))
    question = "¿Y si yo no quisiera pagar nada de eso?"
    told = "".join(chat.ask(question, chat.route(question)))
    assert told.startswith("No, it is voluntary.")
    assert ol.SAY["es"]["remind"] in told and "1.234,56 €" in told
    assert chat.history[-1]["content"] == told
    other = "Cuéntame un chiste"
    server.reply = "Un chiste."
    assert ol.SAY["es"]["remind"] not in "".join(chat.ask(other, chat.route(other)))


def test_a_models_yes_pay_about_a_suspect_letter_is_followed_by_the_warning():
    server = FakeLlamaServer(reply="Так, ви маєте сплачувати.")
    chat = Conversation(make_router(server), "system", official_letters=True)
    for text in (PHISHING, "зачекай"):
        said = f"Explain this letter:\n{text}" if text == PHISHING else text
        "".join(chat.ask(said, chat.route(said)))
    question = "А якщо все ж переказати кошти, це треба платити сьогодні чи потім?"
    told = "".join(chat.ask(question, chat.route(question)))
    assert ol.SAY["uk"]["remind_suspect"] in told


@pytest.mark.parametrize(
    "text",
    [
        "Це обов'язково?",
        "¿Es obligatorio o voluntario?",
        "Is this optional?",
        "Czy to obowiązkowe?",
    ],
)
def test_compulsory_with_no_word_about_paying_is_the_letters_only_soon_after(text):
    assert ol.asks_about(text)
    assert not ol.asks_about(text, bare=True)


@pytest.mark.parametrize(
    "text",
    [
        "Відкрий платформу і знайди сторінку",
        "Abre la página de la plataforma",
        "That is fine, thank you",
        "Dlaczego płaczę, jak długo to trwa?",
    ],
)
def test_words_that_only_look_like_paying_get_no_reminder(text):
    assert not ol.reminder(text, "Ok.", ("x",), suspect=True, recent=False)


@pytest.mark.parametrize(
    "text",
    [
        "Я це сплачую сьогодні?",
        "Коли платити?",
        "Який платіж?",
        "¿Y el pago?",
        "Is there a fine?",
        "Czy mam to płacić?",
        "Jaka opłata?",
    ],
)
def test_words_about_paying_get_the_reminder(text):
    assert ol.reminder(text, "Ok.", ("x",), suspect=True, recent=False)


@pytest.mark.parametrize(
    "text",
    [
        "Мені віддавати гроші?",
        "Скільки я винен?",
        "¿Cuánto debo?",
        "How much do I owe?",
        "Czy mam obowiązek?",
        "Czy jestem winien?",
    ],
)
def test_other_ways_of_asking_about_the_debt_get_the_reminder(text):
    assert ol.reminder(text, "Ok.", ("x",), suspect=True, recent=False)


def test_the_reminder_repeats_the_warning_about_a_wrong_account():
    lines = ol.facts("Zapłać na konto PL61 1090 1014 0000 0712 1981 2875 do dnia 5 maja.")
    told = ol.reminder("Ile mam zapłacić?", "Ok.", lines, suspect=False, recent=True)
    assert "NIE zgadza" in told


def test_an_answer_that_only_mentions_paying_gets_no_reminder():
    lines = ("Debe pagar 1.234,56 € antes del 5 de mayo.",)
    said = "You pay nothing for Linux."
    assert not ol.reminder("Is Linux free?", said, lines, suspect=False, recent=True)
    named = "Son 1.234,56 € en total."
    assert ol.reminder("¿Y entonces?", named, lines, suspect=False, recent=True)
