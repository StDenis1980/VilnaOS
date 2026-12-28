# SPDX-License-Identifier: GPL-3.0-or-later
"""Normalize inflected city names in weather queries to nominative case.

Supports Ukrainian (``uk``), Polish (``pl``), Czech (``cs``), and Lithuanian
(``lt``) using self-contained morphological rules and a small curated exception
table. Strictly offline, stdlib-only, and gated behind ``GLOXI_CITY_CASES``
(off by default).
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
import unicodedata
from collections.abc import Mapping, Sequence

FLAG_ENV = "GLOXI_CITY_CASES"
SUPPORTED_LANGS: frozenset[str] = frozenset({"uk", "pl", "cs", "lt"})
MAX_INPUT_LEN = 128
MAX_TOKENS = 8
MAX_STDIN_BYTES = 65_536

_TRUTHY: frozenset[str] = frozenset({"1", "true", "yes", "on"})
_FALSY: frozenset[str] = frozenset({"0", "false", "no", "off"})

# Bidirectional control, isolate, and mark characters that must never be
# silently transformed inside user-supplied place names.
_BIDI_CODEPOINTS: frozenset[int] = frozenset(
    {
        0x061C,  # ARABIC LETTER MARK
        0x200E,  # LEFT-TO-RIGHT MARK
        0x200F,  # RIGHT-TO-LEFT MARK
        0x202A,  # LRE
        0x202B,  # RLE
        0x202C,  # PDF
        0x202D,  # LRO
        0x202E,  # RLO
        0x2066,  # LRI
        0x2067,  # RLI
        0x2068,  # FSI
        0x2069,  # PDI
    }
)

_CYRILLIC_RE = re.compile(r"[\u0400-\u04FF]")
_LATIN_RE = re.compile(r"[A-Za-z\u00C0-\u024F]")
_PL_DIACRITICS = frozenset("ąćęłńóśźż")
_CS_DIACRITICS = frozenset("áčďéěíňóřšťúůýž")
_LT_DIACRITICS = frozenset("ąčęėįšųūž")
_LT_UNIQUE_SUFFIXES = (
    "iuose",
    "uose",
    "ėse",
    "yse",
    "yje",
    "uje",
    "oje",
    "ėje",
)

# Leading prepositions commonly left attached to a place name in weather
# queries ("у Львові", "we Wrocławiu", "v Praze", "do Krakowa").
_PREPOSITIONS: dict[str, tuple[str, ...]] = {
    "uk": ("у", "в", "во", "до", "із", "зі", "з"),
    "pl": ("we", "w", "do", "ze", "z"),
    "cs": ("ve", "v", "do", "ze", "z"),
    "lt": ("į", "iš"),
}
_ALL_LATIN_PREPOSITIONS: tuple[str, ...] = ("we", "ve", "do", "ze", "iš", "w", "v", "z", "į")

# ---------------------------------------------------------------------------
# Already-nominative / invariant city names that must never be mangled.
# Stored in casefold form for fast O(1) membership checks.
# ---------------------------------------------------------------------------

_INVARIANT_UK: frozenset[str] = frozenset(
    {
        "чернівці",
        "суми",
        "черкаси",
        "бровари",
        "прилуки",
        "лубни",
        "ромни",
        "броди",
        "сарни",
        "афіни",
        "канни",
        "бережани",
        "рогатин",
        "горішні плавні",
        "біла церква",
        "кривий ріг",
        "нова каховка",
        "кам'янець-подільський",
        "івано-франківськ",
        "хмельницький",
        "кропивницький",
        "кам'янське",
        "рівне",
        "берегове",
        "запоріжжя",
        "дніпро",
        "мукачево",
        "дубно",
        "гродно",
        "брно",
        "осло",
        "токіо",
        "торонто",
        "чикаго",
        "більбао",
        "сагунто",
        "порту",
        "баку",
        "турку",
        "оулу",
        "тбілісі",
        "гельсінкі",
        "маямі",
        "нагасакі",
        "сочі",
        "делі",
        "балі",
        "капрі",
        "аліканте",
        "тампере",
        "мальме",
        "катовіце",
        "кельце",
        "ополе",
        "яремче",
        "київ",
        "львів",
        "харків",
        "одеса",
        "полтава",
        "вінниця",
        "житомир",
        "чернігів",
        "херсон",
        "миколаїв",
        "тернопіль",
        "луцьк",
        "ужгород",
        "кременчук",
        "маріуполь",
        "мелітополь",
        "бердянськ",
        "краматорськ",
        "слов'янськ",
        "умань",
        "дрогобич",
        "трускавець",
        "коломия",
        "ніжин",
        "конотоп",
        "шостка",
        "бердичів",
        "коростень",
        "калуш",
        "стрий",
        "бориспіль",
        "ірпінь",
        "буча",
        "фастів",
        "вишгород",
        "обухів",
        "чорноморськ",
        "ізмаїл",
        "олександрія",
        "нікополь",
        "павлоград",
        "ковель",
        "ізюм",
        "миргород",
        "вараш",
        "чортків",
        "кременець",
        "хуст",
        "чоп",
        "рахів",
        "славута",
        "шепетівка",
        "жмеринка",
        "гайсин",
        "козятин",
        "золотоноша",
        "канів",
        "бахмач",
        "глухів",
        "охтирка",
        "тростянець",
        "сміла",
        "валенсія",
        "барселона",
        "мадрид",
        "севілья",
        "малага",
        "сарагоса",
        "кордова",
        "варшава",
        "краків",
        "вроцлав",
        "гданськ",
        "познань",
        "лодзь",
        "люблін",
        "щецин",
        "ольштин",
        "жешув",
        "білосток",
        "прага",
        "відень",
        "берлін",
        "мюнхен",
        "гамбург",
        "кельн",
        "париж",
        "ліон",
        "марсель",
        "ніцца",
        "рим",
        "мілан",
        "венеція",
        "флоренція",
        "неаполь",
        "лондон",
        "дублін",
        "лісабон",
        "брюссель",
        "амстердам",
        "стокгольм",
        "копенгаген",
        "цюрих",
        "женева",
        "берн",
        "грац",
        "лінц",
        "бухарест",
        "будапешт",
        "софія",
        "загреб",
        "любляна",
        "братислава",
        "вільнюс",
        "каунас",
        "клайпеда",
        "рига",
        "таллінн",
        "донецьк",
        "луганськ",
    }
)

_INVARIANT_LATIN: frozenset[str] = frozenset(
    {
        # Polish nominatives
        "katowice",
        "gliwice",
        "kielce",
        "siedlce",
        "mysłowice",
        "świętochłowice",
        "skierniewice",
        "opole",
        "zabrze",
        "zakopane",
        "tychy",
        "suwałki",
        "mikołajki",
        "żory",
        "piekary śląskie",
        "tarnowskie góry",
        "czerniowce",
        "ateny",
        "sumy",
        "ruda śląska",
        "dąbrowa górnicza",
        "zielona góra",
        "jelenia góra",
        "nowy sącz",
        "bielsko-biała",
        "gorzów wielkopolski",
        "stalowa wola",
        "ostrów wielkopolski",
        "piotrków trybunalski",
        "starogard gdański",
        "jastrzębie-zdrój",
        "krynica-zdrój",
        "kędzierzyn-koźle",
        "szklarska poręba",
        "warszawa",
        "kraków",
        "wrocław",
        "gdańsk",
        "poznań",
        "łódź",
        "lublin",
        "szczecin",
        "bydgoszcz",
        "toruń",
        "olsztyn",
        "rzeszów",
        "białystok",
        "gdynia",
        "sopot",
        "częstochowa",
        "radom",
        "sosnowiec",
        "bytom",
        "rybnik",
        "elbląg",
        "płock",
        "wałbrzych",
        "włocławek",
        "tarnów",
        "chorzów",
        "koszalin",
        "kalisz",
        "legnica",
        "grudziądz",
        "jaworzno",
        "słupsk",
        "przemyśl",
        "łomża",
        "zamość",
        "chełm",
        "leszno",
        "gniezno",
        "inowrocław",
        "konin",
        "piła",
        "mielec",
        "krosno",
        "sanok",
        "świnoujście",
        "kołobrzeg",
        "malbork",
        "tczew",
        "sandomierz",
        "cieszyn",
        "oświęcim",
        "bochnia",
        "wieliczka",
        "karpacz",
        "ustka",
        "hel",
        "augustów",
        "giżycko",
        "ełk",
        "będzin",
        "mikołów",
        "pszczyna",
        "nysa",
        "brzeg",
        "świdnica",
        "bolesławiec",
        "głogów",
        "lubin",
        "kłodzko",
        "lębork",
        "chojnice",
        "kwidzyn",
        "kijów",
        "lwów",
        "walencja",
        "madryt",
        "paryż",
        "rzym",
        "praga",
        "wiedeń",
        "monachium",
        "londyn",
        "lizbona",
        "mediolan",
        "wenecja",
        "neapol",
        "florencja",
        "bukareszt",
        "budapeszt",
        "wilno",
        "kowno",
        "ryga",
        "sztokholm",
        "kopenhaga",
        "bruksela",
        "genewa",
        "zurych",
        "sewilla",
        "saragossa",
        "kordoba",
        "charków",
        "dniepr",
        "zaporoże",
        # Czech nominatives
        "praha",
        "brno",
        "ostrava",
        "plzeň",
        "liberec",
        "olomouc",
        "české budějovice",
        "hradec králové",
        "ústí nad labem",
        "pardubice",
        "zlín",
        "havířov",
        "kladno",
        "most",
        "opava",
        "frýdek-místek",
        "jihlava",
        "teplice",
        "karviná",
        "karlovy vary",
        "chomutov",
        "děčín",
        "jablonec nad nisou",
        "mladá boleslav",
        "prostějov",
        "přerov",
        "česká lípa",
        "třebíč",
        "tábor",
        "třinec",
        "znojmo",
        "kolín",
        "příbram",
        "cheb",
        "písek",
        "kroměříž",
        "šumperk",
        "vsetín",
        "valašské meziříčí",
        "litvínov",
        "nový jičín",
        "uherské hradiště",
        "břeclav",
        "hodonín",
        "český těšín",
        "krnov",
        "litoměřice",
        "sokolov",
        "havlíčkův brod",
        "chrudim",
        "strakonice",
        "kopřivnice",
        "klatovy",
        "žďár nad sázavou",
        "bohumín",
        "vyškov",
        "blansko",
        "náchod",
        "jindřichův hradec",
        "kutná hora",
        "mělník",
        "beroun",
        "benešov",
        "nymburk",
        "poděbrady",
        "louny",
        "žatec",
        "turnov",
        "trutnov",
        "svitavy",
        "třeboň",
        "český krumlov",
        "prachatice",
        "mariánské lázně",
        "františkovy lázně",
        "domažlice",
        "rokycany",
        "tachov",
        "sušice",
        "vídeň",
        "berlín",
        "mnichov",
        "drážďany",
        "paříž",
        "řím",
        "londýn",
        "varšava",
        "krakov",
        "vratislav",
        "gdaňsk",
        "kyjev",
        "lvov",
        "oděsa",
        "charkov",
        "bratislava",
        "košice",
        "žilina",
        "nitra",
        "trnava",
        "trenčín",
        "prešov",
        "banská bystrica",
        "budapešť",
        "bukurešť",
        "sofie",
        "záhřeb",
        "lublaň",
        "bělehrad",
        "atény",
        "lisabon",
        "valencie",
        "milán",
        "benátky",
        "florencie",
        "curych",
        "ženeva",
        "brusel",
        "kodaň",
        "štrasburk",
        "norimberk",
        "pasov",
        "linec",
        "salcburk",
        "innsbruck",
        # Lithuanian nominatives
        "vilnius",
        "kaunas",
        "klaipėda",
        "šiauliai",
        "panevėžys",
        "alytus",
        "marijampolė",
        "mažeikiai",
        "jonava",
        "utena",
        "kėdainiai",
        "telšiai",
        "tauragė",
        "ukmergė",
        "visaginas",
        "plungė",
        "kretinga",
        "palanga",
        "radviliškis",
        "šilutė",
        "gargždai",
        "druskininkai",
        "rokiškis",
        "biržai",
        "elektrėnai",
        "kuršėnai",
        "garliava",
        "vilkaviškis",
        "jurbarkas",
        "raseiniai",
        "lentvaris",
        "anykščiai",
        "prienai",
        "joniškis",
        "varėna",
        "kelmė",
        "kaišiadorys",
        "pasvalys",
        "kupiškis",
        "zarasai",
        "skuodas",
        "kazlų rūda",
        "širvintos",
        "molėtai",
        "švenčionėliai",
        "šakiai",
        "šalčininkai",
        "ignalina",
        "kybartai",
        "pabradė",
        "šilalė",
        "pakruojis",
        "nemenčinė",
        "trakai",
        "švenčionys",
        "vievis",
        "lazdijai",
        "kalvarija",
        "rietavas",
        "žiežmariai",
        "eišiškės",
        "ariogala",
        "neringa",
        "birštonas",
        "akmenė",
        "naujoji akmenė",
        "venta",
        "viekšniai",
        "tytuvėnai",
        "užventis",
        "varšuva",
        "krokuva",
        "vroclavas",
        "gdanskas",
        "talinas",
        "kijevas",
        "lvivas",
        "charkivas",
        "berlynas",
        "miunchenas",
        "paryžius",
        "roma",
        "madridas",
        "barselona",
        "valensija",
        "londonas",
        "viena",
        "budapeštas",
        "bukareštas",
        "atėnai",
        "lisabona",
        "briuselis",
        "amsterdamas",
        "stokholmas",
        "helsinkis",
        "oslas",
        "ciurichas",
        "milanas",
        "venecija",
        "neapolis",
        "florencija",
        "liubliana",
        "zagrebas",
        "sofija",
        # Other European & world cities (es, ca, en, de, fr, it, pt, ro, etc.)
        "valencia",
        "valència",
        "barcelona",
        "madrid",
        "sevilla",
        "seville",
        "málaga",
        "malaga",
        "córdoba",
        "còrdova",
        "zaragoza",
        "sagunto",
        "sagunt",
        "alacant",
        "alicante",
        "castelló",
        "girona",
        "lleida",
        "palma",
        "cracovia",
        "cracòvia",
        "kíiv",
        "kyiv",
        "lviv",
        "odesa",
        "brest",
        "paris",
        "parís",
        "london",
        "berlin",
        "munich",
        "hamburg",
        "cologne",
        "rome",
        "milan",
        "florence",
        "venice",
        "naples",
        "vienna",
        "zurich",
        "geneva",
        "brussels",
        "amsterdam",
        "stockholm",
        "oslo",
        "helsinki",
        "copenhagen",
        "lisbon",
        "porto",
        "dublin",
        "athens",
        "bucharest",
        "sofia",
        "zagreb",
        "ljubljana",
        "tallinn",
        "riga",
        "guadalajara",
        "victoria",
        "bilbao",
        "tampere",
        "oulu",
        "turku",
        "malmö",
        "nice",
        "lyon",
        "marseille",
        "lille",
        "nantes",
        "bordeaux",
        "toulouse",
        "strasbourg",
        "prague",
        "warsaw",
        "krakow",
        "wroclaw",
        "gdansk",
        "new york",
        "tokyo",
        "toronto",
        "chicago",
        "miami",
        "tbilisi",
        "baku",
    }
)

# ---------------------------------------------------------------------------
# Curated irregular / ambiguous exception tables (inflected -> nominative).
# ---------------------------------------------------------------------------

_EXCEPTIONS_UK: dict[str, str] = {
    "києві": "Київ",
    "києва": "Київ",
    "львові": "Львів",
    "львова": "Львів",
    "харкові": "Харків",
    "харкова": "Харків",
    "кракові": "Краків",
    "кракова": "Краків",
    "миколаєві": "Миколаїв",
    "миколаєва": "Миколаїв",
    "чернігові": "Чернігів",
    "чернігова": "Чернігів",
    "бердичеві": "Бердичів",
    "бердичева": "Бердичів",
    "фастові": "Фастів",
    "фастова": "Фастів",
    "обухові": "Обухів",
    "обухова": "Обухів",
    "василькові": "Васильків",
    "глухові": "Глухів",
    "каневі": "Канів",
    "канева": "Канів",
    "чорткові": "Чортків",
    "чорткова": "Чортків",
    "рахові": "Рахів",
    "рахова": "Рахів",
    "ірпені": "Ірпінь",
    "ірпеня": "Ірпінь",
    "відні": "Відень",
    "відня": "Відень",
    "дніпрі": "Дніпро",
    "дніпра": "Дніпро",
    "рівному": "Рівне",
    "рівного": "Рівне",
    "береговому": "Берегове",
    "запоріжжі": "Запоріжжя",
    "мукачеві": "Мукачево",
    "мукачевому": "Мукачево",
    "дубні": "Дубно",
    "кам'янському": "Кам'янське",
    "маріуполі": "Маріуполь",
    "мелітополі": "Мелітополь",
    "нікополі": "Нікополь",
    "севастополі": "Севастополь",
    "сімферополі": "Сімферополь",
    "неаполі": "Неаполь",
    "брюсселі": "Брюссель",
    "марселі": "Марсель",
    "умані": "Умань",
    "познані": "Познань",
    "торуні": "Торунь",
    "лодзі": "Лодзь",
    "ковелі": "Ковель",
    "чорнобилі": "Чорнобиль",
    "стрия": "Стрий",
    "стрию": "Стрий",
    "трускавці": "Трускавець",
    "кременці": "Кременець",
    "тростянці": "Тростянець",
    "кременчуці": "Кременчук",
    "кременчуку": "Кременчук",
    "одесі": "Одеса",
    "одеси": "Одеса",
    "полтаві": "Полтава",
    "полтави": "Полтава",
    "варшаві": "Варшава",
    "варшави": "Варшава",
    "барселоні": "Барселона",
    "барселони": "Барселона",
    "празі": "Прага",
    "праги": "Прага",
    "ризі": "Рига",
    "риги": "Рига",
    "малазі": "Малага",
    "женеві": "Женева",
    "любляні": "Любляна",
    "братиславі": "Братислава",
    "клайпеді": "Клайпеда",
    "сарагосі": "Сарагоса",
    "кордові": "Кордова",
    "севільї": "Севілья",
    "смілі": "Сміла",
    "бучі": "Буча",
    "славуті": "Славута",
    "золотоноші": "Золотоноша",
    "білостоці": "Білосток",
    "ніцці": "Ніцца",
    "чернівцях": "Чернівці",
    "чернівців": "Чернівці",
    "сумах": "Суми",
    "сум": "Суми",
    "черкасах": "Черкаси",
    "черкас": "Черкаси",
    "броварах": "Бровари",
    "прилуках": "Прилуки",
    "лубнах": "Лубни",
    "ромнах": "Ромни",
    "бродах": "Броди",
    "сарнах": "Сарни",
    "афінах": "Афіни",
    "каннах": "Канни",
    "бережанах": "Бережани",
    "білій церкві": "Біла Церква",
    "білої церкви": "Біла Церква",
    "кривому розі": "Кривий Ріг",
    "кривого рогу": "Кривий Ріг",
    "новій каховці": "Нова Каховка",
    "кам'янці-подільському": "Кам'янець-Подільський",
    "горішніх плавнях": "Горішні Плавні",
    "могилеві-подільському": "Могилів-Подільський",
    "корсуні-шевченківському": "Корсунь-Шевченківський",
}

_EXCEPTIONS_PL: dict[str, str] = {
    "warszawie": "Warszawa",
    "warszawy": "Warszawa",
    "łodzi": "Łódź",
    "wiedniu": "Wiedeń",
    "wiednia": "Wiedeń",
    "pradze": "Praga",
    "pragi": "Praga",
    "rydze": "Ryga",
    "odesie": "Odesa",
    "odessie": "Odesa",
    "maladze": "Malaga",
    "kordobie": "Kordoba",
    "sewilli": "Sewilla",
    "saragossie": "Saragossa",
    "barcelonie": "Barcelona",
    "lizbonie": "Lizbona",
    "genewie": "Genewa",
    "brukseli": "Bruksela",
    "kopenhadze": "Kopenhaga",
    "częstochowie": "Częstochowa",
    "bratysławie": "Bratysława",
    "lublanie": "Lublana",
    "sofii": "Sofia",
    "gdyni": "Gdynia",
    "pile": "Piła",
    "nysie": "Nysa",
    "legnicy": "Legnica",
    "świdnicy": "Świdnica",
    "łomży": "Łomża",
    "bochni": "Bochnia",
    "wieliczce": "Wieliczka",
    "ustce": "Ustka",
    "pszczyne": "Pszczyna",
    "pszczynie": "Pszczyna",
    "bydgoszczy": "Bydgoszcz",
    "zamościu": "Zamość",
    "grudziądzu": "Grudziądz",
    "opolu": "Opole",
    "zabrzu": "Zabrze",
    "zakopanem": "Zakopane",
    "świnoujściu": "Świnoujście",
    "zaporożu": "Zaporoże",
    "wilnie": "Wilno",
    "kownie": "Kowno",
    "krośnie": "Krosno",
    "lesznie": "Leszno",
    "gnieźnie": "Gniezno",
    "jaworznie": "Jaworzno",
    "brnie": "Brno",
    "włocławku": "Włocławek",
    "włocławka": "Włocławek",
    "bolesławcu": "Bolesławiec",
    "sosnowcu": "Sosnowiec",
    "mielcu": "Mielec",
    "białymstoku": "Białystok",
    "białegostoku": "Białystok",
    "dnieprze": "Dniepr",
    "kołobrzegu": "Kołobrzeg",
    "brzegu": "Brzeg",
    "neapolu": "Neapol",
    "tarnopolu": "Tarnopol",
    "radomiu": "Radom",
    "bytomiu": "Bytom",
    "oświęcimiu": "Oświęcim",
    "przemyślu": "Przemyśl",
    "karpaczu": "Karpacz",
    "sandomierzu": "Sandomierz",
    "ełku": "Ełk",
    "helu": "Hel",
    "sanoku": "Sanok",
    "tczewie": "Tczew",
    "kielcach": "Kielce",
    "siedlcach": "Siedlce",
    "czerniowcach": "Czerniowce",
    "tychach": "Tychy",
    "suwałkach": "Suwałki",
    "mikołajkach": "Mikołajki",
    "żorach": "Żory",
    "atenach": "Ateny",
    "sumach": "Sumy",
    "chojnicach": "Chojnice",
    "zielonej górze": "Zielona Góra",
    "jeleniej górze": "Jelenia Góra",
    "nowym sączu": "Nowy Sącz",
    "bielsku-białej": "Bielsko-Biała",
    "gorzowie wielkopolskim": "Gorzów Wielkopolski",
    "stalowej woli": "Stalowa Wola",
    "dąbrowie górniczej": "Dąbrowa Górnicza",
    "rudzie śląskiej": "Ruda Śląska",
    "ostrowie wielkopolskim": "Ostrów Wielkopolski",
    "piotrkowie trybunalskim": "Piotrków Trybunalski",
    "tarnowskich górach": "Tarnowskie Góry",
    "piekarach śląskich": "Piekary Śląskie",
    "starogardzie gdańskim": "Starogard Gdański",
    "jastrzębiu-zdroju": "Jastrzębie-Zdrój",
    "krynicy-zdroju": "Krynica-Zdrój",
    "kędzierzynie-koźlu": "Kędzierzyn-Koźle",
    "szklarskiej porębie": "Szklarska Poręba",
}

_EXCEPTIONS_CS: dict[str, str] = {
    "praze": "Praha",
    "prahy": "Praha",
    "brně": "Brno",
    "brna": "Brno",
    "plzni": "Plzeň",
    "plzně": "Plzeň",
    "liberci": "Liberec",
    "liberce": "Liberec",
    "olomouci": "Olomouc",
    "olomouce": "Olomouc",
    "kladně": "Kladno",
    "kladna": "Kladno",
    "znojmě": "Znojmo",
    "znojma": "Znojmo",
    "blansku": "Blansko",
    "blanska": "Blansko",
    "písku": "Písek",
    "píska": "Písek",
    "žatci": "Žatec",
    "třinci": "Třinec",
    "linci": "Linec",
    "vídni": "Vídeň",
    "vídně": "Vídeň",
    "kodani": "Kodaň",
    "paříži": "Paříž",
    "paříže": "Paříž",
    "třebíči": "Třebíč",
    "kroměříži": "Kroměříž",
    "břeclavi": "Břeclav",
    "vratislavi": "Vratislav",
    "budapešti": "Budapešť",
    "bukurešti": "Bukurešť",
    "lublani": "Lublaň",
    "příbrami": "Příbram",
    "chrudimi": "Chrudim",
    "neapoli": "Neapol",
    "karviné": "Karviná",
    "sušici": "Sušice",
    "třeboni": "Třeboň",
    "žilině": "Žilina",
    "nitře": "Nitra",
    "oděse": "Oděsa",
    "barceloně": "Barcelona",
    "ženevě": "Ženeva",
    "seville": "Sevilla",
    "rize": "Riga",
    "malaze": "Malaga",
    "táboře": "Tábor",
    "mostě": "Most",
    "mostu": "Most",
    "chebu": "Cheb",
    "náchodě": "Náchod",
    "berouně": "Beroun",
    "mělníku": "Mělník",
    "mělníce": "Mělník",
    "římě": "Řím",
    "říma": "Řím",
    "londýně": "Londýn",
    "lisabonu": "Lisabon",
    "miláně": "Milán",
    "milánu": "Milán",
    "bruselu": "Brusel",
    "záhřebu": "Záhřeb",
    "bělehradě": "Bělehrad",
    "bělehradu": "Bělehrad",
    "madridu": "Madrid",
    "madridě": "Madrid",
    "klatovech": "Klatovy",
    "lounech": "Louny",
    "svitavách": "Svitavy",
    "poděbradech": "Poděbrady",
    "benátkách": "Benátky",
    "aténách": "Atény",
    "drážďanech": "Drážďany",
    "českých budějovicích": "České Budějovice",
    "hradci králové": "Hradec Králové",
    "karlových varech": "Karlovy Vary",
    "mladé boleslavi": "Mladá Boleslav",
    "české lípě": "Česká Lípa",
    "novém jičíně": "Nový Jičín",
    "českém těšíně": "Český Těšín",
    "českém krumlově": "Český Krumlov",
    "havlíčkově brodě": "Havlíčkův Brod",
    "jindřichově hradci": "Jindřichův Hradec",
    "kutné hoře": "Kutná Hora",
    "mariánských lázních": "Mariánské Lázně",
    "františkových lázních": "Františkovy Lázně",
    "uherském hradišti": "Uherské Hradiště",
    "valašském meziříčí": "Valašské Meziříčí",
    "frýdku-místku": "Frýdek-Místek",
    "bánské bystrici": "Banská Bystrica",
    "banské bystrici": "Banská Bystrica",
    "jablonci nad nisou": "Jablonec nad Nisou",
    "žďáru nad sázavou": "Žďár nad Sázavou",
    "žďáře nad sázavou": "Žďár nad Sázavou",
}

_EXCEPTIONS_LT: dict[str, str] = {
    "kaune": "Kaunas",
    "kauno": "Kaunas",
    "visagine": "Visaginas",
    "jurbarke": "Jurbarkas",
    "skuode": "Skuodas",
    "rietave": "Rietavas",
    "birštone": "Birštonas",
    "vroclave": "Vroclavas",
    "gdanske": "Gdanskas",
    "taline": "Talinas",
    "kijeve": "Kijevas",
    "lvive": "Lvivas",
    "charkive": "Charkivas",
    "berlyne": "Berlynas",
    "miunchene": "Miunchenas",
    "madride": "Madridas",
    "londone": "Londonas",
    "budapešte": "Budapeštas",
    "bukarešte": "Bukareštas",
    "amsterdame": "Amsterdamas",
    "stokholme": "Stokholmas",
    "osle": "Oslas",
    "ciuriche": "Ciurichas",
    "milane": "Milanas",
    "zagrebe": "Zagrebas",
    "širvintose": "Širvintos",
    "vilniaus": "Vilnius",
    "klaipėdos": "Klaipėda",
    "šiaulių": "Šiauliai",
    "panevėžio": "Panevėžys",
    "alytaus": "Alytus",
    "marijampolės": "Marijampolė",
    "kazlų rūdoje": "Kazlų Rūda",
    "naujojoje akmenėje": "Naujoji Akmenė",
}

_CS_SPECIFIC: dict[str, str] = {
    "hamburku": "Hamburk",
    "hamburgu": "Hamburk",
}


def enabled(env: Mapping[str, str] | None = None) -> bool:
    """Return True only when ``GLOXI_CITY_CASES`` is explicitly truthy."""
    mapping = os.environ if env is None else env
    raw = mapping.get(FLAG_ENV)
    if not isinstance(raw, str):
        return False
    val = raw.strip().lower()
    if val in _TRUTHY:
        return True
    if val in _FALSY:
        return False
    return False


def canonical_lang(lang: str | None) -> str | None:
    """Normalize a locale string (e.g. ``uk_UA`` or ``pl-PL``) to its base code."""
    if not isinstance(lang, str):
        return None
    raw = lang.strip().lower()
    if not raw or raw == "auto":
        return None
    base = raw.replace("-", "_").split("_", 1)[0].split("@", 1)[0]
    return base or None


def _has_control_or_bidi(text: str) -> bool:
    """Reject control characters and BiDi override/isolate/mark code points."""
    for ch in text:
        cp = ord(ch)
        if cp < 0x20 or cp == 0x7F or cp in _BIDI_CODEPOINTS:
            return True
        if unicodedata.category(ch) in ("Cc", "Cf", "Cs", "Co"):
            return True
    return False


def _has_unsafe_chars(text: str) -> bool:
    """Reject digits and path/shell/regex metacharacters inside a place name."""
    return any(ch.isdigit() or ch in "/\\;:|<>?*[]{}()=+$^" for ch in text)


def _apply_case(template: str, target: str) -> str:
    """Preserve ALL CAPS, all-lowercase, or Title Case from ``template``."""
    letters = [c for c in template if c.isalpha()]
    if not letters:
        return target
    if all(c.isupper() for c in letters):
        return target.upper()
    if all(c.islower() for c in letters):
        return target.lower()
    return target


# Apostrophes people type inside Ukrainian names: the modifier letter ʼ and the
# typographic ’. The tables and rules are written with the straight apostrophe.
_EDGE_PUNCT = "?!.,;:\"'’ʼ"
_APOSTROPHES = str.maketrans({"’": "'", "ʼ": "'"})


def _straight_apostrophes(text: str) -> str:
    """``text`` with ʼ and ’ written as the straight apostrophe (same length)."""
    return text.translate(_APOSTROPHES)


# Ordinary Ukrainian words of time that are not places, but whose endings the case
# rules would cut or rewrite: "сьогодні" -> "сьогодн", "вранці" -> "вранка".
# A phrase that contains one of them is left as written.
_ORDINARY_UK_WORDS: frozenset[str] = frozenset(
    {
        # days
        "сьогодні",
        "вчора",
        "завтра",
        "післязавтра",
        "позавчора",
        # parts of the day
        "вранці",
        "уранці",
        "зранку",
        "спозаранку",
        "щоранку",
        "ввечері",
        "увечері",
        "вночі",
        "уночі",
        "щоночі",
        "вдень",
        "удень",
        "пополудні",
        "опівдні",
        "опівночі",
        "напередодні",
        "ранку",
        "ночі",
        "півночі",
        "світанку",
        # weeks, months, seasons
        "тижні",
        "вихідні",
        "місяці",
        "році",
        "годині",
        "хвилині",
        "секунді",
        "влітку",
        "взимку",
        "навесні",
        "весні",
        "осені",
        "зимі",
        "літі",
        "січні",
        "лютім",
        "березні",
        "квітні",
        "травні",
        "червні",
        "липні",
        "серпні",
        "вересні",
        "жовтні",
        "листопаді",
        "грудні",
        # weekdays in the cases a message uses
        "понеділку",
        "вівторку",
        "середині",
        "п'ятниці",
        "неділі",
        # other common adverbs
        "тоді",
        "відтоді",
        "досі",
        "надалі",
        "надворі",
        "заході",
        "сході",
    }
)


def _ordinary_uk_phrase(text: str) -> bool:
    """Whether ``text`` contains an ordinary Ukrainian time word (not a place)."""
    words = _straight_apostrophes(text).casefold().split()
    return any(word.strip(_EDGE_PUNCT) in _ORDINARY_UK_WORDS for word in words)


def _strip_preposition(text: str, lang: str | None) -> str:
    """Strip a leading weather preposition when followed by a city name."""
    parts = text.split(None, 1)
    if len(parts) != 2:
        return text
    first, rest = parts[0], parts[1].strip()
    if len(rest) < 3:
        return text
    low_first = first.casefold()
    if lang in _PREPOSITIONS:
        allowed = _PREPOSITIONS[lang]
    elif _CYRILLIC_RE.search(rest):
        allowed = _PREPOSITIONS["uk"]
    else:
        allowed = _ALL_LATIN_PREPOSITIONS
    if low_first in allowed:
        return rest
    return text


def _detect_lang(text: str) -> str | None:
    """Best-effort language detection for ``uk``, ``pl``, ``cs``, ``lt``."""
    if _CYRILLIC_RE.search(text):
        return "uk"
    if not _LATIN_RE.search(text):
        return None
    low = text.casefold()
    if low in _EXCEPTIONS_LT:
        return "lt"
    if low in _EXCEPTIONS_CS:
        return "cs"
    if low in _EXCEPTIONS_PL:
        return "pl"
    if any(low.endswith(suf) for suf in _LT_UNIQUE_SUFFIXES):
        return "lt"
    if any(ch in "ėįū" for ch in low):
        return "lt"
    if any(ch in "ěřůďťňáéíý" for ch in low):
        return "cs"
    if any(ch in _PL_DIACRITICS for ch in low):
        return "pl"
    if any(ch in _CS_DIACRITICS for ch in low):
        return "cs"
    return None


# ---------------------------------------------------------------------------
# Per-language morphological rules
# ---------------------------------------------------------------------------


def _normalize_uk(text: str) -> str:
    straight = _straight_apostrophes(text)
    if straight != text:
        # Look the name up as written with the straight apostrophe, then give the
        # answer back with the apostrophe the person typed.
        result = _normalize_uk(straight)
        if result == straight:
            return text
        typed = next(ch for ch in text if ch in "’ʼ")
        if len(result) == len(text):
            return "".join(
                original if changed == "'" and original in "’ʼ" else changed
                for original, changed in zip(text, result, strict=True)
            )
        return result.replace("'", typed)
    low = text.casefold()
    if low in _INVARIANT_UK:
        return text
    if low in _EXCEPTIONS_UK:
        return _apply_case(text, _EXCEPTIONS_UK[low])

    if "-" in text:
        head, tail = text.rsplit("-", 1)
        if len(tail) >= 4:
            norm_tail = _normalize_uk(tail)
            if norm_tail != tail:
                return f"{head}-{norm_tail}"
        return text

    if len(low) < 4:
        return text

    if low.endswith("ії"):
        return _apply_case(text, text[:-2] + "ія")
    if low.endswith("иї") and len(low) >= 5:
        return _apply_case(text, text[:-2] + "ия")
    if low.endswith(("ському", "цькому")) and len(low) >= 8:
        return _apply_case(text, text[:-3] + "ий")
    if low.endswith(("ську", "цьку", "зьку", "ська", "цька", "зька")) and len(low) >= 6:
        return _apply_case(text, text[:-1])
    if low.endswith("полі") and len(low) >= 6:
        return _apply_case(text, text[:-3] + "іль")
    if low.endswith(("бурзі", "борзі")) and len(low) >= 7:
        return _apply_case(text, text[:-2] + "г")
    if low.endswith(("граді", "городі")) and len(low) >= 7:
        return _apply_case(text, text[:-1])
    if low.endswith("иці") and len(low) >= 6:
        return _apply_case(text, text[:-1] + "я")
    if low.endswith("ці") and len(low) >= 5 and low[-3] in "вртндслкпм":
        return _apply_case(text, text[:-2] + "ка")
    if low.endswith(("ху", "гу", "ку")) and len(low) >= 5:
        return _apply_case(text, text[:-1])
    if low.endswith("і") and len(low) >= 4 and low[-2] not in "аеєиіїоуюяь'":
        return _apply_case(text, text[:-1])
    return text


def _normalize_pl(text: str) -> str:
    low = text.casefold()
    if low in _INVARIANT_LATIN:
        return text
    if low in _EXCEPTIONS_PL:
        return _apply_case(text, _EXCEPTIONS_PL[low])

    if "-" in text:
        head, tail = text.rsplit("-", 1)
        if len(tail) >= 4:
            norm_tail = _normalize_pl(tail)
            if norm_tail != tail:
                return f"{head}-{norm_tail}"
        return text

    if len(low) < 4:
        return text

    if low.endswith("owie") and len(low) >= 6:
        return _apply_case(text, text[:-4] + "ów")
    if low.endswith("owa") and len(low) >= 5:
        return _apply_case(text, text[:-3] + "ów")
    if low.endswith("icach") and len(low) >= 7:
        return _apply_case(text, text[:-3] + "e")
    if low.endswith("cji") and len(low) >= 6:
        return _apply_case(text, text[:-1] + "a")
    if low.endswith(("sku", "cku", "zku", "ska", "cka")) and len(low) >= 5:
        return _apply_case(text, text[:-1])
    if low.endswith("wiu") and len(low) >= 6:
        return _apply_case(text, text[:-2])
    if low.endswith("niu") and len(low) >= 6:
        return _apply_case(text, text[:-3] + "ń")
    if low.endswith("szcie") and len(low) >= 7:
        return _apply_case(text, text[:-3] + "t")
    if low.endswith("cie") and len(low) >= 6:
        return _apply_case(text, text[:-3] + "t")
    if low.endswith("dzie") and len(low) >= 6:
        return _apply_case(text, text[:-3])
    if low.endswith(("inie", "ynie")) and len(low) >= 6:
        return _apply_case(text, text[:-2])
    if low.endswith(("anie", "onie", "enie")) and len(low) >= 6:
        return _apply_case(text, text[:-2])
    if low.endswith("mie") and len(low) >= 5:
        return _apply_case(text, text[:-2])
    if low.endswith(("ku", "gu", "chu", "żu", "szu")) and len(low) >= 5:
        return _apply_case(text, text[:-1])
    return text


def _normalize_cs(text: str, *, explicit: bool) -> str:
    low = text.casefold()
    if explicit and low in _CS_SPECIFIC:
        return _apply_case(text, _CS_SPECIFIC[low])
    if low in _INVARIANT_LATIN:
        return text
    if low in _EXCEPTIONS_CS:
        return _apply_case(text, _EXCEPTIONS_CS[low])

    if "-" in text:
        head, tail = text.rsplit("-", 1)
        if len(tail) >= 4:
            norm_tail = _normalize_cs(tail, explicit=explicit)
            if norm_tail != tail:
                return f"{head}-{norm_tail}"
        return text

    if len(low) < 4:
        return text

    if low.endswith("icích") and len(low) >= 7:
        return _apply_case(text, text[:-3] + "e")
    if low.endswith("ici") and len(low) >= 6:
        return _apply_case(text, text[:-1] + "e")
    if low.endswith("anech") and len(low) >= 7:
        return _apply_case(text, text[:-3] + "y")
    if low.endswith("avě") and len(low) >= 5:
        return _apply_case(text, text[:-1] + "a")
    if low.endswith(("ově", "evě")) and len(low) >= 5:
        return _apply_case(text, text[:-1])
    if low.endswith(("íně", "ýně")) and len(low) >= 5:
        return _apply_case(text, text[:-1])
    if low.endswith("ii") and len(low) >= 5:
        return _apply_case(text, text[:-1] + "e")
    if low.endswith(("burku", "berku", "perku", "sku", "cku", "chu")) and len(low) >= 6:
        return _apply_case(text, text[:-1])
    if explicit and low.endswith("ova") and len(low) >= 5:
        return _apply_case(text, text[:-1])
    if explicit and low.endswith("ku") and len(low) >= 5:
        return _apply_case(text, text[:-1])
    return text


def _normalize_lt(text: str, *, explicit: bool) -> str:
    low = text.casefold()
    if low in _INVARIANT_LATIN:
        return text
    if low in _EXCEPTIONS_LT:
        return _apply_case(text, _EXCEPTIONS_LT[low])

    if len(low) < 4:
        return text

    if low.endswith("iuose") and len(low) >= 7:
        return _apply_case(text, text[:-4] + "ai")
    if low.endswith("uose") and len(low) >= 6:
        return _apply_case(text, text[:-4] + "ai")
    if low.endswith("ėse") and len(low) >= 5:
        return _apply_case(text, text[:-1])
    if low.endswith("yse") and len(low) >= 5:
        return _apply_case(text, text[:-1])
    if low.endswith("yje") and len(low) >= 5:
        stem = text[:-3]
        if stem.casefold().endswith(("ž", "al")):
            return _apply_case(text, stem + "ys")
        return _apply_case(text, stem + "is")
    if low.endswith("uje") and len(low) >= 5:
        return _apply_case(text, text[:-2] + "s")
    if low.endswith("oje") and len(low) >= 5:
        return _apply_case(text, text[:-3] + "a")
    if low.endswith("ėje") and len(low) >= 5:
        return _apply_case(text, text[:-2])
    if explicit and low.endswith("e") and len(low) >= 4 and low[-2] not in "aeiouyėįū":
        return _apply_case(text, text[:-1] + "as")
    return text


def to_nominative(
    place: str,
    *,
    lang: str | None = None,
    env: Mapping[str, str] | None = None,
    force: bool = False,
) -> str:
    """Convert an inflected city name to nominative case for ``uk``/``pl``/``cs``/``lt``.

    Off by default unless ``GLOXI_CITY_CASES=1`` (or ``force=True``).
    Never raises on adversarial or malformed input; oversized or unsafe inputs
    are returned unchanged.
    """
    if not isinstance(place, str):
        return ""
    if not force and not enabled(env):
        return place
    if not place or len(place) > MAX_INPUT_LEN:
        return place
    if _has_control_or_bidi(place):
        return place

    stripped = place.strip()
    if not stripped:
        return place

    cleaned = stripped.rstrip("?!.,;:")
    if not cleaned or _has_unsafe_chars(cleaned):
        return place

    tokens = cleaned.split()
    if len(tokens) > MAX_TOKENS:
        return place

    canon = canonical_lang(lang)
    if canon is not None and canon not in SUPPORTED_LANGS:
        return cleaned

    low_clean = cleaned.casefold()
    if low_clean in _INVARIANT_UK or low_clean in _INVARIANT_LATIN:
        return cleaned

    candidate = _strip_preposition(cleaned, canon)
    if _CYRILLIC_RE.search(candidate) and _ordinary_uk_phrase(candidate):
        return candidate
    low_cand = candidate.casefold()
    if low_cand in _INVARIANT_UK or low_cand in _INVARIANT_LATIN:
        return candidate

    target_lang = canon if canon is not None else _detect_lang(candidate)
    if target_lang == "uk":
        return _normalize_uk(candidate)
    if target_lang == "pl":
        return _normalize_pl(candidate)
    if target_lang == "cs":
        return _normalize_cs(candidate, explicit=(canon == "cs"))
    if target_lang == "lt":
        return _normalize_lt(candidate, explicit=(canon == "lt"))

    if canon is None and _LATIN_RE.search(candidate):
        pl_try = _normalize_pl(candidate)
        if pl_try != candidate:
            return pl_try
        cs_try = _normalize_cs(candidate, explicit=False)
        if cs_try != candidate:
            return cs_try

    return candidate


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m gloxi.city_cases",
        description=(
            "Normalize inflected city names (uk/pl/cs/lt) to nominative case. "
            "Disabled by default unless GLOXI_CITY_CASES=1 or --enable is set."
        ),
    )
    parser.add_argument(
        "places",
        nargs="*",
        help="One or more city names (or prepositional phrases) to normalize.",
    )
    parser.add_argument(
        "--lang",
        default="auto",
        help="Language code: auto, uk, pl, cs, lt (default: auto).",
    )
    parser.add_argument(
        "--enable",
        action="store_true",
        help=f"Enable normalization even when {FLAG_ENV} is not set.",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        dest="as_json",
        help="Emit results as JSON.",
    )
    parser.add_argument(
        "--stdin",
        action="store_true",
        help=f"Read newline-separated places from stdin (max {MAX_STDIN_BYTES} bytes).",
    )
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    """CLI entry point. Exit codes: 0 ok, 1 disabled, 2 usage/input error."""
    parser = _build_parser()
    try:
        args = parser.parse_args(argv)
    except SystemExit as exc:
        code = exc.code if isinstance(exc.code, int) else 2
        return 0 if code == 0 else 2

    if not args.enable and not enabled():
        sys.stderr.write(f"city_cases is disabled by default; set {FLAG_ENV}=1 or pass --enable.\n")
        return 1

    lang_arg = canonical_lang(args.lang)
    if args.lang != "auto" and lang_arg not in SUPPORTED_LANGS:
        sys.stderr.write(f"Unsupported --lang value: {args.lang!r}\n")
        return 2

    items: list[str] = list(args.places)
    if args.stdin:
        raw_bytes = sys.stdin.buffer.read(MAX_STDIN_BYTES + 1)
        if len(raw_bytes) > MAX_STDIN_BYTES:
            sys.stderr.write(f"stdin exceeds {MAX_STDIN_BYTES} bytes limit.\n")
            return 2
        try:
            decoded = raw_bytes.decode("utf-8")
        except UnicodeDecodeError:
            sys.stderr.write("stdin is not valid UTF-8.\n")
            return 2
        items.extend(line for line in decoded.splitlines() if line.strip())

    if not items:
        sys.stderr.write("Provide at least one place name or pass --stdin.\n")
        return 2

    results: list[dict[str, str]] = []
    for item in items:
        if len(item) > MAX_INPUT_LEN:
            sys.stderr.write(f"Input exceeds {MAX_INPUT_LEN} characters limit.\n")
            return 2
        nom = to_nominative(item, lang=lang_arg, force=True)
        results.append({"input": item, "nominative": nom})

    if args.as_json:
        sys.stdout.write(json.dumps(results, ensure_ascii=False, indent=2) + "\n")
    else:
        for row in results:
            sys.stdout.write(row["nominative"] + "\n")
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
