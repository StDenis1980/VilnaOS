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


# The functions of gloxi.own.calc (``--set fn``): the same shape, other expressions.
FN_CASES: list[tuple[str, str, dict[str, str]]] = [
    ("sqrt", "sqrt(144)", {
        "uk": "Чому дорівнює квадратний корінь із 144?",
        "en": "What is the square root of 144?",
        "es": "¿Cuál es la raíz cuadrada de 144?",
        "pl": "Ile wynosi pierwiastek kwadratowy z 144?",
        "de": "Was ist die Quadratwurzel aus 144?",
        "fr": "Quelle est la racine carrée de 144 ?",
        "it": "Qual è la radice quadrata di 144?",
        "ro": "Cât este rădăcina pătrată a lui 144?",
        "cs": "Kolik je druhá odmocnina ze 144?",
        "lt": "Kiek yra kvadratinė šaknis iš 144?",
    }),
    ("round", "round(3.14159; 2)", {
        "uk": "Округли 3,14159 до двох знаків після коми.",
        "en": "Round 3.14159 to two decimal places.",
        "es": "Redondea 3,14159 a dos decimales.",
        "pl": "Zaokrąglij 3,14159 do dwóch miejsc po przecinku.",
        "de": "Runde 3,14159 auf zwei Nachkommastellen.",
        "fr": "Arrondis 3,14159 à deux décimales.",
        "it": "Arrotonda 3,14159 a due decimali.",
        "ro": "Rotunjește 3,14159 la două zecimale.",
        "cs": "Zaokrouhli 3,14159 na dvě desetinná místa.",
        "lt": "Suapvalink 3,14159 iki dviejų skaitmenų po kablelio.",
    }),
    ("avg", "avg(4; 8; 15; 16; 23; 42)", {
        "uk": "Яке середнє арифметичне чисел 4, 8, 15, 16, 23 і 42?",
        "en": "What is the average of 4, 8, 15, 16, 23 and 42?",
        "es": "¿Cuál es el promedio de 4, 8, 15, 16, 23 y 42?",
        "pl": "Jaka jest średnia z liczb 4, 8, 15, 16, 23 i 42?",
        "de": "Was ist der Durchschnitt von 4, 8, 15, 16, 23 und 42?",
        "fr": "Quelle est la moyenne de 4, 8, 15, 16, 23 et 42 ?",
        "it": "Qual è la media di 4, 8, 15, 16, 23 e 42?",
        "ro": "Care este media numerelor 4, 8, 15, 16, 23 și 42?",
        "cs": "Jaký je průměr čísel 4, 8, 15, 16, 23 a 42?",
        "lt": "Koks yra skaičių 4, 8, 15, 16, 23 ir 42 vidurkis?",
    }),
    ("compound", "round(compound(1000; 5%; 10); 2)", {
        "uk": (
            "Вклад 1000 під 5% річних зі складними відсотками на 10 років. "
            "Скільки буде в кінці? До центів."
        ),
        "en": (
            "A deposit of 1000 at 5% a year, compounded yearly for 10 years. "
            "How much at the end? To the cent."
        ),
        "es": (
            "Un depósito de 1000 al 5% anual con interés compuesto durante 10 años. "
            "¿Cuánto hay al final? Al céntimo."
        ),
        "pl": (
            "Lokata 1000 na 5% rocznie z kapitalizacją roczną przez 10 lat. "
            "Ile będzie na końcu? Do grosza."
        ),
        "de": (
            "Eine Einlage von 1000 zu 5% im Jahr mit Zinseszins über 10 Jahre. "
            "Wie viel am Ende? Auf den Cent genau."
        ),
        "fr": (
            "Un dépôt de 1000 à 5 % par an en intérêts composés sur 10 ans. "
            "Combien à la fin ? Au centime."
        ),
        "it": (
            "Un deposito di 1000 al 5% annuo con interesse composto per 10 anni. "
            "Quanto alla fine? Al centesimo."
        ),
        "ro": (
            "Un depozit de 1000 cu 5% pe an, dobândă compusă, 10 ani. "
            "Cât va fi la final? La cent."
        ),
        "cs": (
            "Vklad 1000 při 5 % ročně se složeným úročením na 10 let. "
            "Kolik bude na konci? Na haléř."
        ),
        "lt": (
            "Indėlis 1000 su 5% per metus, sudėtinės palūkanos 10 metų. "
            "Kiek bus pabaigoje? Iki cento."
        ),
    }),
    ("loan", "round(pmt(3.5%/12; 300; 200000); 2)", {
        "uk": "Кредит 200000 на 25 років під 3,5% річних. Який щомісячний платіж? До центів.",
        "en": (
            "A loan of 200000 for 25 years at 3.5% a year. "
            "What is the monthly payment? To the cent."
        ),
        "es": (
            "Un préstamo de 200000 a 25 años al 3,5% anual. "
            "¿Cuál es la cuota mensual? Al céntimo."
        ),
        "pl": "Kredyt 200000 na 25 lat, 3,5% rocznie. Jaka jest miesięczna rata? Do grosza.",
        "de": (
            "Ein Kredit von 200000 über 25 Jahre zu 3,5% im Jahr. "
            "Wie hoch ist die Monatsrate? Auf den Cent genau."
        ),
        "fr": "Un prêt de 200000 sur 25 ans à 3,5 % par an. Quelle est la mensualité ? Au centime.",
        "it": (
            "Un prestito di 200000 a 25 anni al 3,5% annuo. "
            "Qual è la rata mensile? Al centesimo."
        ),
        "ro": "Un credit de 200000 pe 25 de ani cu 3,5% pe an. Care este rata lunară? La cent.",
        "cs": "Úvěr 200000 na 25 let při 3,5 % ročně. Jaká je měsíční splátka? Na haléř.",
        "lt": "Paskola 200000 25 metų su 3,5% per metus. Kokia mėnesinė įmoka? Iki cento.",
    }),
]  # fmt: skip


PCT_CASES: list[tuple[str, str, dict[str, str]]] = [
    ("up", "250 * (1 + 18%)", {
        "uk": "Збільш 250 на 18%.",
        "en": "Increase 250 by 18%.",
        "es": "Aumenta 250 en un 18%.",
        "pl": "Zwiększ 250 o 18%.",
        "de": "Erhöhe 250 um 18%.",
        "fr": "Augmente 250 de 18 %.",
        "it": "Aumenta 250 del 18%.",
        "ro": "Mărește 250 cu 18%.",
        "cs": "Zvyš 250 o 18 %.",
        "lt": "Padidink 250 18%.",
    }),
    ("down", "250 * (1 - 18%)", {
        "uk": "Зменш 250 на 18%.",
        "en": "Decrease 250 by 18%.",
        "es": "Disminuye 250 en un 18%.",
        "pl": "Zmniejsz 250 o 18%.",
        "de": "Verringere 250 um 18%.",
        "fr": "Diminue 250 de 18 %.",
        "it": "Diminuisci 250 del 18%.",
        "ro": "Micșorează 250 cu 18%.",
        "cs": "Sniž 250 o 18 %.",
        "lt": "Sumažink 250 18%.",
    }),
    ("share", "45 / 180 * 100", {
        "uk": "Скільки відсотків становить 45 від 180?",
        "en": "What percent is 45 of 180?",
        "es": "¿Qué porcentaje es 45 de 180?",
        "pl": "Ile procent stanowi 45 z 180?",
        "de": "Wie viel Prozent sind 45 von 180?",
        "fr": "Quel pourcentage représente 45 sur 180 ?",
        "it": "Che percentuale è 45 su 180?",
        "ro": "Câte procente reprezintă 45 din 180?",
        "cs": "Kolik procent je 45 ze 180?",
        "lt": "Kiek procentų yra 45 iš 180?",
    }),
]  # fmt: skip


STORY_CASES: list[tuple[str, str, dict[str, str]]] = [
    ("down", "1200 * (1 - 23%)", {
        "uk": "Куртка коштувала 1200 грн, її уцінили на 23%. Скільки вона коштує тепер?",
        "en": "A jacket cost 1200 and was marked down by 23%. How much does it cost now?",
        "es": "Un abrigo costaba 1200 y lo rebajaron un 23%. ¿Cuánto cuesta ahora?",
        "pl": "Kurtka kosztowała 1200 zł i ją przeceniono o 23%. Ile kosztuje teraz?",
        "de": "Eine Jacke kostete 1200 Euro und wurde um 23% reduziert. Wie viel kostet sie jetzt?",
        "fr": "Une veste à 1200 € a baissé de 23%. Combien coûte-t-elle maintenant ?",
        "it": "Una giacca costava 1200 euro ed è stata scontata del 23%. Quanto costa adesso?",
        "ro": "O geacă costa 1200 de lei și a fost ieftinită cu 23%. Cât costă acum?",
        "cs": "Bunda stála 1200 Kč a zlevnili ji o 23%. Kolik stojí teď?",
        "lt": "Striukė kainavo 1200 eurų ir ją atpigino 23%. Kiek ji kainuoja dabar?",
    }),
    ("up", "80 * (1 + 15%)", {
        "uk": "Товар коштував 80 грн, а потім подорожчав на 15%. Скільки він коштує тепер?",
        "en": "A ticket cost 80 and its price went up by 15%. How much is it now?",
        "es": "Una entrada costaba 80 euros y su precio subió un 15%. ¿Cuánto cuesta ahora?",
        "pl": "Bilet kosztował 80 zł, a potem jego cena wzrosła o 15%. Ile kosztuje teraz?",
        "de": "Ein Ticket kostete 80 Euro, dann stieg der Preis um 15%. Wie viel kostet es jetzt?",
        "fr": "Un billet à 80 € a augmenté de 15%. Combien coûte-t-il maintenant ?",
        "it": "Un biglietto costava 80 euro, poi il prezzo è salito del 15%. Quanto costa adesso?",
        "ro": "Un bilet costa 80 de lei, apoi prețul a crescut cu 15%. Cât costă acum?",
        "cs": "Lístek stál 80 Kč a pak jeho cena vzrostla o 15%. Kolik stojí teď?",
        "lt": "Bilietas kainavo 80 eurų, paskui jo kaina pakilo 15%. Kiek jis kainuoja dabar?",
    }),
    ("save", "23% of 1200", {
        "uk": "Знижка 23% на куртку за 1200 грн. Скільки я заощаджу?",
        "en": "A jacket costs 1200 and has a 23% discount. How much do I save?",
        "es": "Un abrigo cuesta 1200 euros y tiene un 23% de descuento. ¿Cuánto ahorro?",
        "pl": "Kurtka kosztuje 1200 zł i ma 23% zniżki. Ile oszczędzę?",
        "de": "Eine Jacke kostet 1200 Euro und hat 23% Rabatt. Wie viel spare ich?",
        "fr": "Une veste coûte 1200 euros avec 23% de remise. Combien est-ce que j'économise ?",
        "it": "Una giacca costa 1200 euro con il 23% di sconto. Quanto risparmio?",
        "ro": "O geacă costă 1200 de lei cu o reducere de 23%. Cât economisesc?",
        "cs": "Bunda stojí 1200 Kč a je na ni sleva 23%. Kolik ušetřím?",
        "lt": "Striukė kainuoja 1200 eurų, nuolaida 23%. Kiek sutaupysiu?",
    }),
    ("tip", "64 * (1 + 15%)", {
        "uk": "Рахунок у кафе 64 євро, чайові 15%. Скільки всього треба заплатити?",
        "en": "The restaurant bill is 64 euros and the tip is 15%. What is the total?",
        "es": "La cuenta es de 64 euros y la propina es del 15%. ¿Cuánto es el total?",
        "pl": "Rachunek wynosi 64 zł, a napiwek 15%. Ile to razem?",
        "de": "Die Rechnung beträgt 64 Euro, das Trinkgeld 15%. Wie viel ist es insgesamt?",
        "fr": "L'addition est de 64 euros et le pourboire de 15%. Combien cela fait-il au total ?",
        "it": "Il conto è di 64 euro e la mancia è del 15%. Quanto fa in totale?",
        "ro": "Nota de plată este 64 de lei, bacșișul 15%. Cât face în total?",
        "cs": "Účet je 64 Kč a spropitné 15%. Kolik to je celkem?",
        "lt": "Sąskaita 64 eurai, arbatpinigiai 15%. Kiek iš viso reikia sumokėti?",
    }),
]  # fmt: skip


WORDS_CASES: list[tuple[str, str, dict[str, str]]] = [
    ("tens", "25 * 4", {
        "uk": "Скільки буде двадцять п'ять помножити на чотири?",
        "en": "What is twenty-five times four?",
        "es": "¿Cuánto es veinticinco multiplicado por cuatro?",
        "pl": "Ile to jest dwadzieścia pięć razy cztery?",
        "de": "Wie viel ist fünfundzwanzig mal vier?",
        "fr": "Combien font vingt-cinq fois quatre ?",
        "it": "Quanto fa venticinque moltiplicato per quattro?",
        "ro": "Cât este douăzeci și cinci înmulțit cu patru?",
        "cs": "Kolik je dvacet pět krát čtyři?",
        "lt": "Kiek yra dvidešimt penki padauginta iš keturi?",
    }),
    ("hundreds", "200 / 4", {
        "uk": "Скільки буде двісті поділити на чотири?",
        "en": "What is two hundred divided by four?",
        "es": "¿Cuánto es doscientos dividido entre cuatro?",
        "pl": "Ile to jest dwieście podzielone przez cztery?",
        "de": "Wie viel ist zweihundert geteilt durch vier?",
        "fr": "Combien font deux cents divisé par quatre ?",
        "it": "Quanto fa duecento diviso per quattro?",
        "ro": "Cât este două sute împărțit la patru?",
        "cs": "Kolik je dvě stě děleno čtyřmi?",
        "lt": "Kiek yra du šimtai padalinta iš keturi?",
    }),
    ("chain", "3 * 4 + 5", {
        "uk": "Скільки буде 3 помножити на 4 плюс 5?",
        "en": "What is 3 times 4 plus 5?",
        "es": "¿Cuánto es 3 multiplicado por 4 más 5?",
        "pl": "Ile to jest 3 razy 4 plus 5?",
        "de": "Wie viel ist 3 mal 4 plus 5?",
        "fr": "Combien font 3 fois 4 plus 5 ?",
        "it": "Quanto fa 3 moltiplicato per 4 più 5?",
        "ro": "Cât este 3 înmulțit cu 4 plus 5?",
        "cs": "Kolik je 3 krát 4 plus 5?",
        "lt": "Kiek yra 3 padauginta iš 4 plius 5?",
    }),
]  # fmt: skip


WEEKDAY_SUNDAY = (
    r"(?i)(?:неділ|sunday|domingo|niedziel|sonntag|dimanche|domenica|duminic|ned[eě]l|sekmadien)"
)
DATE_CASES: list[tuple[str, str, dict[str, str]]] = [
    ("add", r"2027-02-01", {
        "uk": "Яка дата буде через 45 днів після 2026-12-18? Відповідь у форматі РРРР-ММ-ДД.",
        "en": "What is the date 45 days after 2026-12-18? Answer as YYYY-MM-DD.",
        "es": "¿Qué fecha es 45 días después de 2026-12-18? Responde como AAAA-MM-DD.",
        "pl": "Jaka data wypada 45 dni po 2026-12-18? Odpowiedz w formacie RRRR-MM-DD.",
        "de": "Welches Datum ist 45 Tage nach dem 2026-12-18? Antworte als JJJJ-MM-TT.",
        "fr": "Quelle est la date 45 jours après le 2026-12-18 ? Réponds au format AAAA-MM-JJ.",
        "it": "Che data è 45 giorni dopo il 2026-12-18? Rispondi come AAAA-MM-GG.",
        "ro": "Ce dată este la 45 de zile după 2026-12-18? Răspunde ca AAAA-LL-ZZ.",
        "cs": "Jaké datum je 45 dní po 2026-12-18? Odpověz ve tvaru RRRR-MM-DD.",
        "lt": "Kokia data yra praėjus 45 dienoms po 2026-12-18? Atsakyk formatu MMMM-MM-DD.",
    }),
    ("diff", r"(?<![\d.,-])73(?![\d])", {
        "uk": "Скільки днів між 2026-12-18 і 2027-03-01?",
        "en": "How many days are there between 2026-12-18 and 2027-03-01?",
        "es": "¿Cuántos días hay entre 2026-12-18 y 2027-03-01?",
        "pl": "Ile dni jest między 2026-12-18 a 2027-03-01?",
        "de": "Wie viele Tage liegen zwischen 2026-12-18 und 2027-03-01?",
        "fr": "Combien de jours y a-t-il entre le 2026-12-18 et le 2027-03-01 ?",
        "it": "Quanti giorni ci sono tra 2026-12-18 e 2027-03-01?",
        "ro": "Câte zile sunt între 2026-12-18 și 2027-03-01?",
        "cs": "Kolik dní je mezi 2026-12-18 a 2027-03-01?",
        "lt": "Kiek dienų yra tarp 2026-12-18 ir 2027-03-01?",
    }),
    ("weekday", WEEKDAY_SUNDAY, {
        "uk": "Який день тижня 2027-03-14?",
        "en": "What day of the week is 2027-03-14?",
        "es": "¿Qué día de la semana es 2027-03-14?",
        "pl": "Jaki dzień tygodnia to 2027-03-14?",
        "de": "Welcher Wochentag ist der 2027-03-14?",
        "fr": "Quel jour de la semaine est le 2027-03-14 ?",
        "it": "Che giorno della settimana è il 2027-03-14?",
        "ro": "Ce zi a săptămânii este 2027-03-14?",
        "cs": "Který den v týdnu je 2027-03-14?",
        "lt": "Kokia savaitės diena yra 2027-03-14?",
    }),
]  # fmt: skip


def exact(expr: str) -> Fraction:
    """The exact value of the few expression shapes used above."""
    return {
        "48371 * 927": Fraction(48371 * 927),
        "7 / 16": Fraction(7, 16),
        "18.5% of 2340": Fraction(185, 1000) * 2340,
        "7 ^ 9": Fraction(7**9),
        "(1250 - 387) * 14 + 96 / 8": Fraction((1250 - 387) * 14) + Fraction(96, 8),
        "849 * (1 - 35%)": 849 * (1 - Fraction(35, 100)),
        "sqrt(144)": Fraction(12),
        "round(3.14159; 2)": Fraction(314, 100),
        "avg(4; 8; 15; 16; 23; 42)": Fraction(108, 6),
        "round(compound(1000; 5%; 10); 2)": Fraction(162889, 100),
        "round(pmt(3.5%/12; 300; 200000); 2)": Fraction(100125, 100),
        "250 * (1 + 18%)": Fraction(295),
        "250 * (1 - 18%)": Fraction(205),
        "45 / 180 * 100": Fraction(25),
        "25 * 4": Fraction(100),
        "200 / 4": Fraction(50),
        "3 * 4 + 5": Fraction(17),
        "1200 * (1 - 23%)": 1200 * (1 - Fraction(23, 100)),
        "80 * (1 + 15%)": 80 * (1 + Fraction(15, 100)),
        "23% of 1200": Fraction(23, 100) * 1200,
        "64 * (1 + 15%)": 64 * (1 + Fraction(15, 100)),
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


def main(which: str = "calc") -> None:
    """Print a set: ``calc`` (arithmetic) or ``fn`` (the functions of gloxi.own.calc)."""
    fn = which == "fn"
    pct = which == "pct"
    words = which == "words"
    dates = which == "date"
    story = which == "story"
    print("# SPDX-License-Identifier: GPL-3.0-or-later")
    print("#")
    if dates:
        print("# Date set for gloxi-bench (--tasks calc-date): date_math, ten languages: a date")
        print("# after N days, the days between two dates, and the day of the week.")
    elif story:
        print("# Story set for gloxi-bench (--tasks calc-story): a price, a rise or a cut by a")
        print("# percent, a discount and a tip, written as a short story, ten languages.")
    elif words:
        print("# Words set for gloxi-bench (--tasks calc-words): numbers of several words, and")
        print("# a chain of operations, ten languages.")
    elif pct:
        print("# Percent set for gloxi-bench (--tasks calc-pct): increase and decrease by a")
        print("# percent, and what percent one number is of another, ten languages.")
    elif fn:
        print("# Functions set for gloxi-bench (--tasks calc-fn): sqrt, round, avg, compound")
        print("# interest and a loan payment, ten languages. The check is the exact number.")
    else:
        print("# Arithmetic set for gloxi-bench (--tasks calc): the model alone, ten languages,")
        print("# six kinds. The check is the exact number.")
    print(
        "# Generated by tools/make_calc_cases.py"
        + (
            " fn"
            if fn
            else " story"
            if story
            else " pct"
            if pct
            else " words"
            if words
            else " date"
            if dates
            else ""
        )
        + "; do not edit by"
    )
    print("# hand. tests/test_calc_cases.py checks gloxi.own.calc gives the same numbers, so this")
    print("# set also guards the engine.")
    for kind, expr, texts in (
        DATE_CASES
        if dates
        else STORY_CASES
        if story
        else WORDS_CASES
        if words
        else PCT_CASES
        if pct
        else FN_CASES
        if fn
        else CASES
    ):
        rx = expr if dates else number_regex(exact(expr))
        for lang, prompt in texts.items():
            print()
            print("[[task]]")
            prefix = {
                "date": "calcdate",
                "words": "calcwords",
                "story": "calcstory",
                "pct": "calcpct",
                "fn": "calcfn",
            }.get(which, "calc")
            print(f'id = "{prefix}-{lang}-{kind}"')
            print('category = "розрахунки"')
            print(f'prompt = "{prompt}"')
            print("checks = { regex = '" + rx + "' }")


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else "calc")
    sys.stdout.flush()
