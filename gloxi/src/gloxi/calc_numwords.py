# SPDX-License-Identifier: GPL-3.0-or-later
"""Cardinal numbers written as one word, ten languages, for ``gloxi.calc_words``.

"seven times eight" becomes "7 times 8" before the rules read it. Only the numbers
0-20, the tens up to 90 and "hundred" are listed, in the nominative; a number written
as several words ("twenty-five") is not read at all (the caller sees two numbers side
by side and gives the message to the model). "one" and its likes are left out: they
are also the article ("un", "ein", "one of"). The word forms were written from grammar,
not checked by native speakers.
"""

from __future__ import annotations

# (number, words). A word listed twice for two numbers is a bug the tests catch.
_RAW: tuple[tuple[int, str], ...] = (
    # English
    (0, "zero"), (2, "two"), (3, "three"), (4, "four"), (5, "five"), (6, "six"),
    (7, "seven"), (8, "eight"), (9, "nine"), (10, "ten"), (12, "twelve"), (13, "thirteen"),
    (14, "fourteen"), (15, "fifteen"), (16, "sixteen"), (17, "seventeen"), (18, "eighteen"),
    (19, "nineteen"), (20, "twenty"), (30, "thirty"), (40, "forty"), (50, "fifty"),
    (60, "sixty"), (70, "seventy"), (80, "eighty"), (90, "ninety"), (100, "hundred"),
    # Spanish ("once" is also English)
    (0, "cero"), (2, "dos"), (3, "tres"), (4, "cuatro"), (5, "cinco"), (6, "seis"),
    (7, "siete"), (8, "ocho"), (9, "nueve"), (10, "diez"), (12, "doce"), (13, "trece"),
    (14, "catorce"), (15, "quince"), (16, "dieciséis"), (17, "diecisiete"),
    (18, "dieciocho"), (19, "diecinueve"), (20, "veinte"), (30, "treinta"),
    (40, "cuarenta"), (50, "cincuenta"), (60, "sesenta"), (70, "setenta"), (80, "ochenta"),
    (90, "noventa"), (100, "cien"),
    # Polish
    (2, "dwa"), (3, "trzy"), (4, "cztery"), (5, "pięć"), (6, "sześć"), (7, "siedem"),
    (8, "osiem"), (9, "dziewięć"), (10, "dziesięć"), (11, "jedenaście"), (12, "dwanaście"),
    (13, "trzynaście"), (14, "czternaście"), (15, "piętnaście"), (16, "szesnaście"),
    (17, "siedemnaście"), (18, "osiemnaście"), (19, "dziewiętnaście"), (20, "dwadzieścia"),
    (30, "trzydzieści"), (40, "czterdzieści"), (50, "pięćdziesiąt"), (60, "sześćdziesiąt"),
    (70, "siedemdziesiąt"), (80, "osiemdziesiąt"), (90, "dziewięćdziesiąt"), (100, "sto"),
    # German
    (0, "null"), (2, "zwei"), (3, "drei"), (4, "vier"), (5, "fünf"), (6, "sechs"),
    (7, "sieben"), (8, "acht"), (9, "neun"), (10, "zehn"), (11, "elf"), (12, "zwölf"),
    (13, "dreizehn"), (14, "vierzehn"), (15, "fünfzehn"), (16, "sechzehn"),
    (17, "siebzehn"), (18, "achtzehn"), (19, "neunzehn"), (20, "zwanzig"),
    (30, "dreißig"), (40, "vierzig"), (50, "fünfzig"), (60, "sechzig"), (70, "siebzig"),
    (80, "achtzig"), (90, "neunzig"), (100, "hundert"),
    # French ("cent" is also the English coin; "seize" and the rest are single words)
    (0, "zéro"), (2, "deux"), (3, "trois"), (4, "quatre"), (5, "cinq"), (6, "six"),
    (7, "sept"), (8, "huit"), (9, "neuf"), (10, "dix"), (11, "onze"), (12, "douze"),
    (13, "treize"), (14, "quatorze"), (15, "quinze"), (16, "seize"), (20, "vingt"),
    (30, "trente"), (40, "quarante"), (50, "cinquante"), (60, "soixante"),
    # Italian
    (2, "due"), (3, "tre"), (4, "quattro"), (5, "cinque"), (6, "sei"), (7, "sette"),
    (8, "otto"), (9, "nove"), (10, "dieci"), (11, "undici"), (12, "dodici"), (13, "tredici"),
    (14, "quattordici"), (15, "quindici"), (16, "sedici"), (17, "diciassette"),
    (18, "diciotto"), (19, "diciannove"), (20, "venti"), (30, "trenta"), (40, "quaranta"),
    (50, "cinquanta"), (60, "sessanta"), (70, "settanta"), (80, "ottanta"),
    (90, "novanta"),
    # Romanian
    (2, "doi"), (2, "două"), (3, "trei"), (4, "patru"), (5, "cinci"), (6, "șase"),
    (7, "șapte"), (8, "opt"), (9, "nouă"), (10, "zece"), (11, "unsprezece"),
    (12, "doisprezece"), (13, "treisprezece"), (14, "paisprezece"), (15, "cincisprezece"),
    (16, "șaisprezece"), (17, "șaptesprezece"), (18, "optsprezece"), (19, "nouăsprezece"),
    (20, "douăzeci"), (30, "treizeci"), (40, "patruzeci"), (50, "cincizeci"),
    (60, "șaizeci"), (70, "șaptezeci"), (80, "optzeci"), (90, "nouăzeci"),
    # Czech
    (0, "nula"), (2, "dva"), (2, "dvě"), (3, "tři"), (4, "čtyři"), (5, "pět"), (6, "šest"),
    (7, "sedm"), (8, "osm"), (9, "devět"), (10, "deset"), (11, "jedenáct"),
    (12, "dvanáct"), (13, "třináct"), (14, "čtrnáct"), (15, "patnáct"), (16, "šestnáct"),
    (17, "sedmnáct"), (18, "osmnáct"), (19, "devatenáct"), (20, "dvacet"),
    (30, "třicet"), (40, "čtyřicet"), (50, "padesát"), (60, "šedesát"), (70, "sedmdesát"),
    (80, "osmdesát"), (90, "devadesát"),
    # Lithuanian
    (0, "nulis"), (2, "du"), (2, "dvi"), (3, "trys"), (4, "keturi"), (5, "penki"),
    (6, "šeši"), (7, "septyni"), (8, "aštuoni"), (9, "devyni"), (10, "dešimt"),
    (11, "vienuolika"), (12, "dvylika"), (13, "trylika"), (14, "keturiolika"),
    (15, "penkiolika"), (16, "šešiolika"), (17, "septyniolika"), (18, "aštuoniolika"),
    (19, "devyniolika"), (20, "dvidešimt"), (30, "trisdešimt"), (40, "keturiasdešimt"),
    (50, "penkiasdešimt"), (60, "šešiasdešimt"), (70, "septyniasdešimt"),
    (80, "aštuoniasdešimt"), (90, "devyniasdešimt"), (100, "šimtas"),
    # Ukrainian
    (0, "нуль"), (2, "два"), (2, "дві"), (3, "три"), (4, "чотири"), (5, "п'ять"),
    (6, "шість"), (7, "сім"), (8, "вісім"), (9, "дев'ять"), (10, "десять"),
    (11, "одинадцять"), (12, "дванадцять"), (13, "тринадцять"), (14, "чотирнадцять"),
    (15, "п'ятнадцять"), (16, "шістнадцять"), (17, "сімнадцять"), (18, "вісімнадцять"),
    (19, "дев'ятнадцять"), (20, "двадцять"), (30, "тридцять"), (40, "сорок"),
    (50, "п'ятдесят"), (60, "шістдесят"), (70, "сімдесят"), (80, "вісімдесят"),
    (90, "дев'яносто"), (100, "сто"),
)  # fmt: skip
