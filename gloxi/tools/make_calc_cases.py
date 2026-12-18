# SPDX-License-Identifier: GPL-3.0-or-later
"""Writes ``src/gloxi/bench/calc_cases.toml``: arithmetic questions in ten languages.

Each case is (expression for ``gloxi.own.calc``, question per language). The
expected number comes from exact ``Fraction`` arithmetic here, not from the
model and not from ``calculate``; ``tests/test_calc_cases.py`` checks that
``calculate`` agrees with it, so the set measures the model alone
(``gloxi-bench --tasks calc``) and guards the engine at the same time.

    python tools/make_calc_cases.py > src/gloxi/bench/calc_cases.toml
"""

from __future__ import annotations

import sys
from fractions import Fraction

# kind, expression (calculate syntax), then the question per language.
CASES: list[tuple[str, str, dict[str, str]]] = [
    (
        "mul",
        "48371 * 927",
        {
            "uk": "Скільки буде 48371 помножити на 927?",
            "en": "What is 48371 times 927?",
            "es": "¿Cuánto es 48371 por 927?",
            "pl": "Ile to jest 48371 razy 927?",
            "de": "Was ist 48371 mal 927?",
            "fr": "Combien font 48371 fois 927 ?",
            "it": "Quanto fa 48371 per 927?",
            "ro": "Cât face 48371 înmulțit cu 927?",
            "cs": "Kolik je 48371 krát 927?",
            "lt": "Kiek bus 48371 padauginta iš 927?",
        },
    ),
    (
        "div",
        "7 / 16",
        {
            "uk": "Скільки буде 7 поділити на 16? Десятковим дробом.",
            "en": "What is 7 divided by 16? As a decimal.",
            "es": "¿Cuánto es 7 dividido entre 16? En decimal.",
            "pl": "Ile to jest 7 podzielone przez 16? Ułamkiem dziesiętnym.",
            "de": "Was ist 7 geteilt durch 16? Als Dezimalzahl.",
            "fr": "Combien font 7 divisé par 16 ? En décimal.",
            "it": "Quanto fa 7 diviso 16? In decimale.",
            "ro": "Cât face 7 împărțit la 16? Ca zecimală.",
            "cs": "Kolik je 7 děleno 16? Desetinným číslem.",
            "lt": "Kiek bus 7 padalinta iš 16? Dešimtaine trupmena.",
        },
    ),
    (
        "percent",
        "18.5% of 2340",
        {
            "uk": "Скільки становить 18,5% від 2340?",
            "en": "What is 18.5% of 2340?",
            "es": "¿Cuánto es el 18,5% de 2340?",
            "pl": "Ile wynosi 18,5% z 2340?",
            "de": "Wie viel sind 18,5% von 2340?",
            "fr": "Combien font 18,5 % de 2340 ?",
            "it": "Quanto fa il 18,5% di 2340?",
            "ro": "Cât este 18,5% din 2340?",
            "cs": "Kolik je 18,5 % z 2340?",
            "lt": "Kiek yra 18,5% nuo 2340?",
        },
    ),
    (
        "power",
        "7 ^ 9",
        {
            "uk": "Скільки буде 7 у дев'ятому степені?",
            "en": "What is 7 to the power of 9?",
            "es": "¿Cuánto es 7 elevado a la 9?",
            "pl": "Ile to jest 7 do potęgi 9?",
            "de": "Was ist 7 hoch 9?",
            "fr": "Combien font 7 puissance 9 ?",
            "it": "Quanto fa 7 elevato alla 9?",
            "ro": "Cât face 7 la puterea 9?",
            "cs": "Kolik je 7 na devátou?",
            "lt": "Kiek yra 7 devintuoju laipsniu?",
        },
    ),
    (
        "chain",
        "(1250 - 387) * 14 + 96 / 8",
        {
            "uk": "Порахуй (1250 - 387) * 14 + 96 / 8.",
            "en": "Calculate (1250 - 387) * 14 + 96 / 8.",
            "es": "Calcula (1250 - 387) * 14 + 96 / 8.",
            "pl": "Oblicz (1250 - 387) * 14 + 96 / 8.",
            "de": "Berechne (1250 - 387) * 14 + 96 / 8.",
            "fr": "Calcule (1250 - 387) * 14 + 96 / 8.",
            "it": "Calcola (1250 - 387) * 14 + 96 / 8.",
            "ro": "Calculează (1250 - 387) * 14 + 96 / 8.",
            "cs": "Spočítej (1250 - 387) * 14 + 96 / 8.",
            "lt": "Apskaičiuok (1250 - 387) * 14 + 96 / 8.",
        },
    ),
    (
        "discount",
        "849 * (1 - 35%)",
        {
            "uk": "Товар коштує 849, знижка 35%. Яка ціна зі знижкою?",
            "en": "An item costs 849 and has a 35% discount. What is the price after the discount?",
            "es": "Un artículo cuesta 849 con un 35% de descuento. ¿Cuál es el precio final?",
            "pl": "Towar kosztuje 849, zniżka 35%. Jaka jest cena po zniżce?",
            "de": "Ein Artikel kostet 849 mit 35% Rabatt. Wie hoch ist der Preis nach dem Rabatt?",
            "fr": "Un article coûte 849 avec 35 % de remise. Quel est le prix après remise ?",
            "it": "Un articolo costa 849 con il 35% di sconto. Qual è il prezzo scontato?",
            "ro": "Un produs costă 849 cu reducere de 35%. Care este prețul redus?",
            "cs": "Zboží stojí 849 se slevou 35 %. Jaká je cena po slevě?",
            "lt": "Prekė kainuoja 849, nuolaida 35%. Kokia kaina po nuolaidos?",
        },
    ),
]


def exact(expr: str) -> Fraction:
    """The exact value of the few expression shapes used above."""
    return {
        "48371 * 927": Fraction(48371 * 927),
        "7 / 16": Fraction(7, 16),
        "18.5% of 2340": Fraction(185, 1000) * 2340,
        "7 ^ 9": Fraction(7**9),
        "(1250 - 387) * 14 + 96 / 8": Fraction((1250 - 387) * 14) + Fraction(96, 8),
        "849 * (1 - 35%)": 849 * (1 - Fraction(35, 100)),
    }[expr]


def number_regex(value: Fraction) -> str:
    """Matches the number with any thousands separator and a '.' or ',' decimal mark."""
    whole, frac = divmod(abs(value), 1)
    digits = str(int(whole))
    groups = []
    while digits:
        groups.insert(0, digits[-3:])
        digits = digits[:-3]
    sep = r"[ .,\u00a0\u202f]?"
    out = sep.join(groups) if len(groups) > 1 else groups[0]
    if frac:
        # Terminating decimals only (every case here is one).
        text = format(float(frac), ".10f").rstrip("0")[2:]
        out += r"[.,]" + text
    return r"(?<![\d.,])" + out + r"(?![\d])"


def main() -> None:
    print("# SPDX-License-Identifier: GPL-3.0-or-later")
    print("#")
    print("# Arithmetic set for gloxi-bench (--tasks calc): the model alone, ten languages,")
    print("# six kinds. The check is the exact number. Generated by tools/make_calc_cases.py;")
    print("# do not edit by hand. tests/test_calc_cases.py checks gloxi.own.calc gives the")
    print("# same numbers, so this set also guards the engine.")
    for kind, expr, texts in CASES:
        rx = number_regex(exact(expr))
        for lang, prompt in texts.items():
            print()
            print("[[task]]")
            print(f'id = "calc-{lang}-{kind}"')
            print('category = "розрахунки"')
            print(f'prompt = "{prompt}"')
            print("checks = { regex = '" + rx + "' }")


if __name__ == "__main__":
    main()
    sys.stdout.flush()
