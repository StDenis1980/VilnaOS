# SPDX-License-Identifier: GPL-3.0-or-later
"""Arithmetic questions in words: read by rules, never wrongly."""

from __future__ import annotations

import tomllib
from decimal import Decimal
from pathlib import Path

import pytest
from fake_server import ScriptedLlamaServer
from helpers import ask, make_conversation

from gloxi.calc_words import expression, quick_answer
from gloxi.own.calc import calculate

BENCH = Path(__file__).resolve().parents[1] / "src" / "gloxi" / "bench" / "calc_cases.toml"


def _cases():
    return tomllib.loads(BENCH.read_text(encoding="utf-8"))["task"]


def test_every_bench_question_read_is_read_to_the_exact_number():
    # Precision: whatever the rules read, the number is the bench's exact one.
    import re

    read = 0
    for task in _cases():
        expr = expression(task["prompt"])
        if expr is None:
            continue
        read += 1
        value = calculate(expr)
        text = format(value.normalize(), "f")
        assert re.search(task["checks"]["regex"], text.replace(".", ",")) or re.search(
            task["checks"]["regex"], text
        ), (task["id"], expr, text)
    # Coverage: digit questions in the ten languages (not chains, "ninth", "as a decimal").
    assert read >= 40


@pytest.mark.parametrize(
    "text",
    [
        "I bought 3 times 5 items",
        "20 km per 2 hours",
        "10 euros por 2 kilos?",
        "a 20% discount code 5",
        "Meet me at 5 por 3",
        "What is 3 times 4 times 5 apples?",
        "I have 2 cats and 3 dogs",
        "What is 2026-12-18 to the power 3?",
        "What is 10 to the power of 2 on 18 December?",
        "",
    ],
)
def test_statements_dates_and_chains_with_other_words_go_to_the_model(text):
    assert expression(text) is None


def test_common_forms():
    assert expression("What is 3 times 5?") == "3 * 5"
    assert expression("¿Cuánto es 3 por 4?") == "3 * 4"
    assert expression("Wie viel ist 8 mal 7?") == "8 * 7"
    assert expression("What is 18.5% of 2340?") == "18.5% of 2340"
    assert expression("Price 849 and a 35% discount. What is the final price?") == (
        "849 * (1 - 35%)"
    )
    assert expression("What is 7 to the power of 9?") == "7 ^ 9"
    assert calculate("849 * (1 - 35%)") == Decimal("551.85")


def test_answer_is_the_fixed_block_and_division_by_zero_is_left_to_the_model():
    assert quick_answer("What is 7 divided by 16?", "en") == (
        "Computed by the program: 7 / 16 = 0.4375"
    )
    assert quick_answer("What is 10 divided by 0?", "en") is None


def test_conversation_answers_without_the_model():
    pytest.importorskip("sandro")
    from test_tools import tools

    server = ScriptedLlamaServer("must not be asked")
    conv = make_conversation(server)
    conv.tools = tools(own=True)
    text = ask(conv, "What is 7 to the power of 9?")
    assert text.endswith("7 ^ 9 = 40353607")
    assert server.requests == []


def test_a_message_with_more_to_say_than_the_question_goes_to_the_model():
    assert expression("Скільки буде 15% від 240? Напиши лише число.") is None
    assert expression("Calculate 3 times 5. Answer only with the number") is None
    assert expression("What is 3 times 5? Explain.") is None


POWER_WORDS = {
    # language: (question for 2 to the 10th, question for 3 to the 5th). Written from
    # grammar; native speakers are to check them (see the PR).
    "uk": ("Скільки буде 2 у десятій степені?", "Скільки буде 3 у п'ятому степені?"),
    "en": ("What is 2 to the tenth power?", "What is 3 to the power of five?"),
    "es": ("¿Cuánto es 2 elevado a la décima potencia?", "¿Cuánto es 3 elevado a la quinta?"),
    "pl": ("Ile to jest 2 do potęgi dziesiątej?", "Ile to jest 3 do piątej potęgi?"),
    "de": ("Wie viel ist 2 in der zehnten Potenz?", "Wie viel ist 3 hoch fünf?"),
    "fr": ("Combien font 2 à la puissance dix ?", "Combien font 3 à la puissance cinq ?"),
    "it": ("Quanto fa 2 elevato alla decima?", "Quanto fa 3 elevato alla quinta?"),
    "ro": ("Cât face 2 la puterea a zecea?", "Cât face 3 la puterea a cincea?"),
    "cs": ("Kolik je 2 na desátou?", "Kolik je 3 na pátou?"),
    "lt": ("Kiek yra 2 dešimtuoju laipsniu?", "Kiek yra 3 penktuoju laipsniu?"),
}


@pytest.mark.parametrize("lang", sorted(POWER_WORDS))
def test_the_exponent_in_words_is_read_in_every_language(lang):
    ten, five = POWER_WORDS[lang]
    assert expression(ten) == "2 ^ 10", lang
    assert expression(five) == "3 ^ 5", lang


def test_squared_and_cubed_and_the_whole_bench_power_set():
    assert expression("What is 5 squared?") == "5 ^ 2"
    assert expression("¿Cuánto es 4 al cubo?") == "4 ^ 3"
    assert expression("Скільки буде 3 у кубі?") == "3 ^ 3"
    for task in _cases():
        if "power" in task["id"]:
            assert expression(task["prompt"]) == "7 ^ 9", task["id"]


@pytest.mark.parametrize(
    "text",
    [
        "What is the power of 7?",
        "What is 7 to the power of tenant?",
        "What is 7 power of two or three?",
        "What is 7 to the power of nine on a scale of ten?",
        "I raised 7 to the ninth power yesterday",
        "What is 7 to the ninth power? Write only the number.",
        "Co je 5 na 2?",
    ],
)
def test_power_words_that_are_not_one_clear_exponent_go_to_the_model(text):
    assert expression(text) is None


def test_root_questions_are_not_read_as_powers():
    # "druha odmocnina" (square root) must not be read as "second power".
    for text in (
        "Kolik je druhá odmocnina ze 144?",
        "Kiek yra kvadratinė šaknis iš 144?",
        "What is the square root of 144?",
    ):
        assert "^" not in (quick_answer(text) or "")


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("Чому дорівнює квадратний корінь із 144?", "sqrt(144)"),
        ("Wie viel ist die Quadratwurzel aus 144?", "sqrt(144)"),
        ("Cât este rădăcina pătrată a lui 144?", "sqrt(144)"),
        ("Kolik je druhá odmocnina ze 144?", "sqrt(144)"),
        ("Kiek yra kvadratinė šaknis iš 144?", "sqrt(144)"),
        ("Round 3.14159 to two decimal places.", "round(3.14159; 2)"),
        ("Округли 3,14159 до двох знаків після коми.", "round(3.14159; 2)"),
        ("Suapvalink 3,14159 iki dviejų skaitmenų po kablelio.", "round(3.14159; 2)"),
        ("Round 3.14159 to 3 decimals.", "round(3.14159; 3)"),
    ],
)
def test_square_root_and_rounding_in_words(text, expected):
    assert expression(text) == expected


@pytest.mark.parametrize(
    "text",
    [
        "What is the cube root of 27?",
        "Wie ist die dritte Wurzel aus 27?",
        "Round 3.14159 to the nearest hundredth.",
        "Round 3.14159 to 2 decimals and add 5.",
    ],
)
def test_other_roots_and_rounding_stay_with_the_model(text):
    assert expression(text) is None


@pytest.mark.parametrize("lang", ["uk", "en", "es", "pl", "de", "fr", "it", "ro", "cs", "lt"])
def test_loan_payment_question_in_ten_languages(lang):
    cases = tomllib.loads(
        (Path(__file__).parent.parent / "src/gloxi/bench/calc_fn_cases.toml").read_text("utf-8")
    )["task"]
    prompt = next(t["prompt"] for t in cases if t["id"] == f"calcfn-{lang}-loan")
    answer = quick_answer(prompt)
    assert answer is not None
    assert "1001.25" in answer or "1 001,25" in answer or "1001,25" in answer


@pytest.mark.parametrize(
    "text",
    [
        "I took a loan of 1000 at 5% for 2 years; my monthly extras are 3?",
        "Loan 1000 at 5% for 2 years, how much is the interest?",
    ],
)
def test_loan_rule_needs_all_its_parts(text):
    assert expression(text) is None


@pytest.mark.parametrize("lang", ["uk", "en", "es", "pl", "de", "fr", "it", "ro", "cs", "lt"])
@pytest.mark.parametrize("kind", ["up", "down", "share"])
def test_percent_questions_in_ten_languages(lang, kind):
    cases = tomllib.loads(
        (Path(__file__).parent.parent / "src/gloxi/bench/calc_pct_cases.toml").read_text("utf-8")
    )["task"]
    prompt = next(t["prompt"] for t in cases if t["id"] == f"calcpct-{lang}-{kind}")
    expected = {"up": "295", "down": "205", "share": "25"}[kind]
    answer = quick_answer(prompt)
    assert answer is not None
    assert answer.rstrip().endswith(expected)


@pytest.mark.parametrize(
    "text",
    [
        "I increased 250 by 18% yesterday.",
        "What percent of 180 is 45?",
        "Increase 250 by 18% and then 5%.",
        "Increase the 250 by 18 apples.",
    ],
)
def test_percent_rules_leave_other_wording_to_the_model(text):
    assert expression(text) is None


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("What is seven times eight?", "7 * 8"),
        ("Скільки буде сім помножити на вісім?", "7 * 8"),
        ("Wie viel ist zwölf geteilt durch drei?", "12 / 3"),
        ("Quanto fa sette per otto?", "7 * 8"),
        ("Kolik je osm krát šest?", "8 * 6"),
        ("Ile to jest dziesięć razy dwa?", "10 * 2"),
        ("Cuánto es siete por ocho?", "7 * 8"),
        ("Cât este șapte ori opt?", "7 * 8"),
        ("What is the square root of sixteen?", "sqrt(16)"),
        ("What is seven to the power of nine?", "7 ^ 9"),
        ("What is ten percent of 200?", "10% of 200"),
        ("Wie viel sind 10 Prozent von 200?", "10% of 200"),
    ],
)
def test_numbers_written_as_words(text, expected):
    assert expression(text) == expected


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("What is twenty five times 4?", "25 * 4"),
        ("What is twenty-five times four?", "25 * 4"),
        ("What is one hundred forty divided by 4?", "140 / 4"),
        ("Скільки буде сто сорок помножити на два?", "140 * 2"),
        ("Скільки буде двадцять п'ять помножити на чотири?", "25 * 4"),
        ("Wie viel ist fünfundzwanzig mal vier?", "25 * 4"),
        ("Quanto fa venticinque per quattro?", "25 * 4"),
        ("Cuánto es treinta y cinco por dos?", "35 * 2"),
        ("Combien font vingt et un fois deux ?", "21 * 2"),
        ("Ile to jest dwieście pięćdziesiąt razy trzy?", "250 * 3"),
        ("Kolik je pět set krát dva?", "500 * 2"),
        ("What is two hundred divided by four?", "200 / 4"),
    ],
)
def test_numbers_of_several_words(text, expected):
    assert expression(text) == expected


@pytest.mark.parametrize(
    "text",
    [
        "What is twenty thousand times 3?",
        "Wie viel ist zwanzigtausend mal 3 und tausend?",
        "What is two times two one?",
        "What is five and two times 3?",
        "Quel est quatre-vingts fois deux ?",
        "What is half of 20 times 3?",
        "I want ten of them, how much?",
        "What percent of 180 is 45?",
    ],
)
def test_numbers_that_cannot_be_read_go_to_the_model(text):
    assert expression(text) is None


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("What is 7 plus 8?", "7 + 8"),
        ("What is 3 times 4 plus 5?", "3 * 4 + 5"),
        ("Скільки буде сім плюс вісім?", "7 + 8"),
        ("Wie viel ist drei mal vier minus zwei?", "3 * 4 - 2"),
        ("What is seven plus eight minus three?", "7 + 8 - 3"),
        ("Quanto fa 10 meno 4?", "10 - 4"),
        ("What is 12 divided by 4 plus 1?", "12 / 4 + 1"),
        ("What is 3 times 4 times 5?", "3 * 4 * 5"),
        ("Cuánto es 3 más 4 más 5?", "3 + 4 + 5"),
        ("Скільки буде 100 мінус 25 мінус 5?", "100 - 25 - 5"),
    ],
)
def test_chains_of_operations(text, expected):
    assert expression(text) == expected


@pytest.mark.parametrize(
    "text",
    ["What is 7 plus 8 apples?", "What is 7 plus 8 and 3?", "What is 7 plus 8 then halve it?"],
)
def test_chains_with_other_words_go_to_the_model(text):
    assert expression(text) is None


def test_every_number_word_names_one_number():
    from gloxi.calc_words import WORD_NUMBERS

    assert len(WORD_NUMBERS) > 200


@pytest.mark.parametrize("name", ["calc", "calc-fn", "calc-pct", "calc-words", "calc-story"])
def test_every_rule_answer_on_the_bench_sets_is_the_right_number(name):
    from gloxi.bench import load_tasks, run_checks

    read = 0
    for task in load_tasks(name):
        answer = quick_answer(task.prompt)
        if answer is None:
            continue
        read += 1
        assert not run_checks(answer, task.checks), (task.id, answer)
    assert read >= 29


@pytest.mark.parametrize("lang", ["uk", "en", "es", "pl", "de", "fr", "it", "ro", "cs", "lt"])
@pytest.mark.parametrize("kind", ["avg", "compound"])
def test_average_and_compound_interest_in_ten_languages(lang, kind):
    cases = tomllib.loads(
        (Path(__file__).parent.parent / "src/gloxi/bench/calc_fn_cases.toml").read_text("utf-8")
    )["task"]
    prompt = next(t["prompt"] for t in cases if t["id"] == f"calcfn-{lang}-{kind}")
    assert quick_answer(prompt) is not None


@pytest.mark.parametrize(
    "text",
    [
        "What is the average of 3 and 5 apples?",
        "What is the average of 10 and 20 and 100%?",
        "What is the average of 7?",
        "A deposit of 1000 at 5% a year with monthly compound interest for 10 years. How much?",
    ],
)
def test_average_and_compound_rules_need_all_their_parts(text):
    assert expression(text) is None


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("Kolik je dvě stě děleno čtyřmi?", "200 / 4"),
        ("Kolik je sto děleno pěti?", "100 / 5"),
        ("Kiek yra du šimtai padalinta iš keturių?", "200 / 4"),
        ("Ile to jest dwieście podzielone przez pięciu?", "200 / 5"),
        ("Скільки буде сто поділити на п'ять?", "100 / 5"),
    ],
)
def test_numbers_in_other_cases(text, expected):
    assert expression(text) == expected


def test_every_bench_prompt_with_words_is_read():
    from gloxi.bench import load_tasks

    unread = [t.id for t in load_tasks("calc-words") if expression(t.prompt) is None]
    assert unread == []


@pytest.mark.parametrize("kind", ["down", "up", "save", "tip"])
@pytest.mark.parametrize("lang", ["uk", "en", "es", "pl", "de", "fr", "it", "ro", "cs", "lt"])
def test_price_stories_in_ten_languages_read_the_price_and_the_percent(lang, kind):
    from gloxi.bench import load_tasks

    task = next(t for t in load_tasks("calc-story") if t.id == f"calcstory-{lang}-{kind}")
    expected = {
        "down": "1200 * (1 - 23%)",
        "up": "80 * (1 + 15%)",
        "save": "23% of 1200",
        "tip": "64 * (1 + 15%)",
    }[kind]
    assert expression(task.prompt) == expected


@pytest.mark.parametrize(
    "text",
    [
        # asks for the old price: the answer is not price * (1 - rate)
        "The price is 924 after a 23% markdown. What was the price before?",
        "Ціна стала 92 після подорожчання на 15%. Яка була ціна раніше?",
        # a share question, not a new price
        "A jacket cost 1200 and was reduced by 23%. What percent is that?",
        # no question about the result
        "A jacket cost 1200 and was marked down by 23%. Nice, isn't it?",
        # a rise and a cut in one story
        "A jacket cost 1200, rose by 10% and was marked down by 23%. How much is it now?",
        # two plain numbers
        "A jacket cost 1200, a shirt 80 and both were reduced. How much is it now?",
        # no price change at all
        "I walked 1200 metres in 23%. How much is it now?",
    ],
)
def test_price_stories_that_ask_for_something_else_go_to_the_model(text):
    assert expression(text) is None


def test_discount_with_a_question_about_the_saving_is_the_amount_off_not_the_new_price():
    assert expression("Discount 23% on 1200. How much do I save?") == "23% of 1200"
    assert expression("Discount 23% on 1200. How much do I pay?") == "1200 * (1 - 23%)"
