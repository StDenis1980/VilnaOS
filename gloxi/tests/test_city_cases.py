# SPDX-License-Identifier: GPL-3.0-or-later
"""Tests for gloxi.city_cases (uk/pl/cs/lt city nominative normalization)."""

from __future__ import annotations

import ast
import io
import json
import sys
import tomllib
from pathlib import Path

import pytest

from gloxi import city_cases

CORPUS_PATH = Path(__file__).parent / "data" / "weather_cities_corpus.toml"
MODULE_PATH = Path(__file__).resolve().parents[1] / "src" / "gloxi" / "city_cases.py"

# ---------------------------------------------------------------------------
# 330+ (inflected -> nominative) pairs across uk, pl, cs, lt
# ---------------------------------------------------------------------------

UK_PAIRS: list[tuple[str, str]] = [
    # Major Ukrainian cities (locative, genitive, prepositional)
    ("Києві", "Київ"),
    ("у Києві", "Київ"),
    ("Києва", "Київ"),
    ("до Києва", "Київ"),
    ("Львові", "Львів"),
    ("у Львові", "Львів"),
    ("Львова", "Львів"),
    ("до Львова", "Львів"),
    ("Харкові", "Харків"),
    ("у Харкові", "Харків"),
    ("Харкова", "Харків"),
    ("Одесі", "Одеса"),
    ("в Одесі", "Одеса"),
    ("Одеси", "Одеса"),
    ("Дніпрі", "Дніпро"),
    ("у Дніпрі", "Дніпро"),
    ("Дніпра", "Дніпро"),
    ("Запоріжжі", "Запоріжжя"),
    ("Полтаві", "Полтава"),
    ("Вінниці", "Вінниця"),
    ("Житомирі", "Житомир"),
    ("Чернігові", "Чернігів"),
    ("Чернігова", "Чернігів"),
    ("Херсоні", "Херсон"),
    ("Миколаєві", "Миколаїв"),
    ("Миколаєва", "Миколаїв"),
    ("Черкасах", "Черкаси"),
    ("Сумах", "Суми"),
    ("Чернівцях", "Чернівці"),
    ("у Чернівцях", "Чернівці"),
    ("Рівному", "Рівне"),
    ("Тернополі", "Тернопіль"),
    ("Луцьку", "Луцьк"),
    ("Луцька", "Луцьк"),
    ("до Луцька", "Луцьк"),
    ("Гданська", "Гданськ"),
    ("Ужгороді", "Ужгород"),
    ("Хмельницькому", "Хмельницький"),
    ("Кропивницькому", "Кропивницький"),
    ("Івано-Франківську", "Івано-Франківськ"),
    ("в Івано-Франківську", "Івано-Франківськ"),
    ("Кременчуці", "Кременчук"),
    ("Кременчуку", "Кременчук"),
    ("Маріуполі", "Маріуполь"),
    ("Мелітополі", "Мелітополь"),
    ("Бердянську", "Бердянськ"),
    ("Краматорську", "Краматорськ"),
    ("Слов'янську", "Слов'янськ"),
    ("Донецьку", "Донецьк"),
    ("Луганську", "Луганськ"),
    ("Умані", "Умань"),
    ("Дрогобичі", "Дрогобич"),
    ("Трускавці", "Трускавець"),
    ("Коломиї", "Коломия"),
    ("Ніжині", "Ніжин"),
    ("Конотопі", "Конотоп"),
    ("Шостці", "Шостка"),
    ("Бердичеві", "Бердичів"),
    ("Калуші", "Калуш"),
    ("Стрию", "Стрий"),
    ("Борисполі", "Бориспіль"),
    ("Броварах", "Бровари"),
    ("Ірпені", "Ірпінь"),
    ("Бучі", "Буча"),
    ("Фастові", "Фастів"),
    ("Обухові", "Обухів"),
    ("Вишгороді", "Вишгород"),
    ("Олександрії", "Олександрія"),
    ("Нікополі", "Нікополь"),
    ("Павлограді", "Павлоград"),
    ("Ковелі", "Ковель"),
    ("Ізюмі", "Ізюм"),
    ("Миргороді", "Миргород"),
    ("Сарнах", "Сарни"),
    ("Вараші", "Вараш"),
    ("Дубні", "Дубно"),
    ("Чорткові", "Чортків"),
    ("Кременці", "Кременець"),
    ("Хусті", "Хуст"),
    ("Чопі", "Чоп"),
    ("Рахові", "Рахів"),
    ("Мукачеві", "Мукачево"),
    ("Шепетівці", "Шепетівка"),
    ("Жмеринці", "Жмеринка"),
    ("Охтирці", "Охтирка"),
    ("Прилуках", "Прилуки"),
    ("Лубнах", "Лубни"),
    ("Ромнах", "Ромни"),
    ("Бродах", "Броди"),
    ("Білій Церкві", "Біла Церква"),
    ("у Білій Церкві", "Біла Церква"),
    ("Кривому Розі", "Кривий Ріг"),
    ("у Кривому Розі", "Кривий Ріг"),
    ("Новій Каховці", "Нова Каховка"),
    ("Кам'янці-Подільському", "Кам'янець-Подільський"),
    ("Горішніх Плавнях", "Горішні Плавні"),
    # European cities in Ukrainian
    ("Валенсії", "Валенсія"),
    ("у Валенсії", "Валенсія"),
    ("Барселоні", "Барселона"),
    ("Мадриді", "Мадрид"),
    ("в Мадриді", "Мадрид"),
    ("Севільї", "Севілья"),
    ("Малазі", "Малага"),
    ("Сарагосі", "Сарагоса"),
    ("Кордові", "Кордова"),
    ("Варшаві", "Варшава"),
    ("Кракові", "Краків"),
    ("Кракова", "Краків"),
    ("Вроцлаві", "Вроцлав"),
    ("Гданську", "Гданськ"),
    ("Познані", "Познань"),
    ("Лодзі", "Лодзь"),
    ("Любліні", "Люблін"),
    ("Празі", "Прага"),
    ("Відні", "Відень"),
    ("Берліні", "Берлін"),
    ("Мюнхені", "Мюнхен"),
    ("Гамбурзі", "Гамбург"),
    ("Парижі", "Париж"),
    ("Римі", "Рим"),
    ("Мілані", "Мілан"),
    ("Венеції", "Венеція"),
    ("Флоренції", "Флоренція"),
    ("Неаполі", "Неаполь"),
    ("Лондоні", "Лондон"),
    ("Дубліні", "Дублін"),
    ("Лісабоні", "Лісабон"),
    ("Брюсселі", "Брюссель"),
    ("Амстердамі", "Амстердам"),
    ("Стокгольмі", "Стокгольм"),
    ("Копенгагені", "Копенгаген"),
    ("Цюриху", "Цюрих"),
    ("Женеві", "Женева"),
    ("Бухаресті", "Бухарест"),
    ("Будапешті", "Будапешт"),
    ("Софії", "Софія"),
    ("Афінах", "Афіни"),
    ("Загребі", "Загреб"),
    ("Любляні", "Любляна"),
    ("Братиславі", "Братислава"),
    ("Вільнюсі", "Вільнюс"),
    ("Каунасі", "Каунас"),
    ("Клайпеді", "Клайпеда"),
    ("Ризі", "Рига"),
    ("Таллінні", "Таллінн"),
]

PL_PAIRS: list[tuple[str, str]] = [
    ("Krakowie", "Kraków"),
    ("w Krakowie", "Kraków"),
    ("Krakowa", "Kraków"),
    ("do Krakowa", "Kraków"),
    ("Warszawie", "Warszawa"),
    ("w Warszawie", "Warszawa"),
    ("Warszawy", "Warszawa"),
    ("Wrocławiu", "Wrocław"),
    ("we Wrocławiu", "Wrocław"),
    ("Gdańsku", "Gdańsk"),
    ("w Gdańsku", "Gdańsk"),
    ("Gdańska", "Gdańsk"),
    ("Poznaniu", "Poznań"),
    ("w Poznaniu", "Poznań"),
    ("Łodzi", "Łódź"),
    ("w Łodzi", "Łódź"),
    ("Lublinie", "Lublin"),
    ("w Lublinie", "Lublin"),
    ("Szczecinie", "Szczecin"),
    ("Bydgoszczy", "Bydgoszcz"),
    ("Katowicach", "Katowice"),
    ("w Katowicach", "Katowice"),
    ("Toruniu", "Toruń"),
    ("Olsztynie", "Olsztyn"),
    ("Rzeszowie", "Rzeszów"),
    ("Rzeszowa", "Rzeszów"),
    ("Białymstoku", "Białystok"),
    ("Opolu", "Opole"),
    ("Gdyni", "Gdynia"),
    ("Sopocie", "Sopot"),
    ("Zakopanem", "Zakopane"),
    ("Częstochowie", "Częstochowa"),
    ("Radomiu", "Radom"),
    ("Sosnowcu", "Sosnowiec"),
    ("Zabrzu", "Zabrze"),
    ("Bytomiu", "Bytom"),
    ("Gliwicach", "Gliwice"),
    ("Rybniku", "Rybnik"),
    ("Tychach", "Tychy"),
    ("Elblągu", "Elbląg"),
    ("Płocku", "Płock"),
    ("Wałbrzychu", "Wałbrzych"),
    ("Włocławku", "Włocławek"),
    ("Tarnowie", "Tarnów"),
    ("Chorzowie", "Chorzów"),
    ("Koszalinie", "Koszalin"),
    ("Kaliszu", "Kalisz"),
    ("Legnicy", "Legnica"),
    ("Grudziądzu", "Grudziądz"),
    ("Jaworznie", "Jaworzno"),
    ("Słupsku", "Słupsk"),
    ("Kielcach", "Kielce"),
    ("Siedlcach", "Siedlce"),
    ("Przemyślu", "Przemyśl"),
    ("Suwałkach", "Suwałki"),
    ("Łomży", "Łomża"),
    ("Zamościu", "Zamość"),
    ("Chełmie", "Chełm"),
    ("Lesznie", "Leszno"),
    ("Gnieźnie", "Gniezno"),
    ("Inowrocławiu", "Inowrocław"),
    ("Koninie", "Konin"),
    ("Pile", "Piła"),
    ("Krośnie", "Krosno"),
    ("Sanoku", "Sanok"),
    ("Świnoujściu", "Świnoujście"),
    ("Kołobrzegu", "Kołobrzeg"),
    ("Malborku", "Malbork"),
    ("Tczewie", "Tczew"),
    ("Sandomierzu", "Sandomierz"),
    ("Cieszynie", "Cieszyn"),
    ("Oświęcimiu", "Oświęcim"),
    ("Bochni", "Bochnia"),
    ("Wieliczce", "Wieliczka"),
    ("Karpaczu", "Karpacz"),
    ("Ustce", "Ustka"),
    ("Zielonej Górze", "Zielona Góra"),
    ("w Zielonej Górze", "Zielona Góra"),
    ("Jeleniej Górze", "Jelenia Góra"),
    ("Nowym Sączu", "Nowy Sącz"),
    ("Bielsku-Białej", "Bielsko-Biała"),
    ("Gorzowie Wielkopolskim", "Gorzów Wielkopolski"),
    ("Stalowej Woli", "Stalowa Wola"),
    ("Dąbrowie Górniczej", "Dąbrowa Górnicza"),
    ("Rudzie Śląskiej", "Ruda Śląska"),
    # European cities in Polish
    ("Kijowie", "Kijów"),
    ("w Kijowie", "Kijów"),
    ("Lwowie", "Lwów"),
    ("we Lwowie", "Lwów"),
    ("Lwowa", "Lwów"),
    ("Charkowie", "Charków"),
    ("Odesie", "Odesa"),
    ("Walencji", "Walencja"),
    ("Madrycie", "Madryt"),
    ("Barcelonie", "Barcelona"),
    ("Sewilli", "Sewilla"),
    ("Maladze", "Malaga"),
    ("Paryżu", "Paryż"),
    ("Rzymie", "Rzym"),
    ("Pradze", "Praga"),
    ("Wiedniu", "Wiedeń"),
    ("Berlinie", "Berlin"),
    ("Londynie", "Londyn"),
    ("Lizbonie", "Lizbona"),
    ("Mediolanie", "Mediolan"),
    ("Wenecji", "Wenecja"),
    ("Florencji", "Florencja"),
    ("Bukareszcie", "Bukareszt"),
    ("Budapeszcie", "Budapeszt"),
    ("Atenach", "Ateny"),
    ("Wilnie", "Wilno"),
    ("Kownie", "Kowno"),
    ("Rydze", "Ryga"),
    ("Sztokholmie", "Sztokholm"),
    ("Kopenhadze", "Kopenhaga"),
    ("Brukseli", "Bruksela"),
    ("Genewie", "Genewa"),
    ("Zurychu", "Zurych"),
]

CS_PAIRS: list[tuple[str, str]] = [
    ("Praze", "Praha"),
    ("v Praze", "Praha"),
    ("Prahy", "Praha"),
    ("do Prahy", "Praha"),
    ("Brně", "Brno"),
    ("v Brně", "Brno"),
    ("Brna", "Brno"),
    ("do Brna", "Brno"),
    ("Ostravě", "Ostrava"),
    ("v Ostravě", "Ostrava"),
    ("Plzni", "Plzeň"),
    ("v Plzni", "Plzeň"),
    ("Liberci", "Liberec"),
    ("Olomouci", "Olomouc"),
    ("v Olomouci", "Olomouc"),
    ("Pardubicích", "Pardubice"),
    ("Zlíně", "Zlín"),
    ("ve Zlíně", "Zlín"),
    ("Havířově", "Havířov"),
    ("Kladně", "Kladno"),
    ("Mostě", "Most"),
    ("Opavě", "Opava"),
    ("Frýdku-Místku", "Frýdek-Místek"),
    ("Jihlavě", "Jihlava"),
    ("Teplicích", "Teplice"),
    ("Karviné", "Karviná"),
    ("Chomutově", "Chomutov"),
    ("Děčíně", "Děčín"),
    ("Prostějově", "Prostějov"),
    ("Přerově", "Přerov"),
    ("Třebíči", "Třebíč"),
    ("Táboře", "Tábor"),
    ("Třinci", "Třinec"),
    ("Znojmě", "Znojmo"),
    ("Kolíně", "Kolín"),
    ("Příbrami", "Příbram"),
    ("Chebu", "Cheb"),
    ("Písku", "Písek"),
    ("Kroměříži", "Kroměříž"),
    ("Šumperku", "Šumperk"),
    ("Vsetíně", "Vsetín"),
    ("Litvínově", "Litvínov"),
    ("Břeclavi", "Břeclav"),
    ("Hodoníně", "Hodonín"),
    ("Krnově", "Krnov"),
    ("Litoměřicích", "Litoměřice"),
    ("Sokolově", "Sokolov"),
    ("Chrudimi", "Chrudim"),
    ("Strakonicích", "Strakonice"),
    ("Kopřivnici", "Kopřivnice"),
    ("Klatovech", "Klatovy"),
    ("Bohumíně", "Bohumín"),
    ("Vyškově", "Vyškov"),
    ("Blansku", "Blansko"),
    ("Náchodě", "Náchod"),
    ("Mělníku", "Mělník"),
    ("Berouně", "Beroun"),
    ("Benešově", "Benešov"),
    ("Nymburku", "Nymburk"),
    ("Poděbradech", "Poděbrady"),
    ("Lounech", "Louny"),
    ("Žatci", "Žatec"),
    ("Turnově", "Turnov"),
    ("Trutnově", "Trutnov"),
    ("Svitavách", "Svitavy"),
    ("Třeboni", "Třeboň"),
    ("Prachaticích", "Prachatice"),
    ("Domažlicích", "Domažlice"),
    ("Rokycanech", "Rokycany"),
    ("Tachově", "Tachov"),
    ("Sušici", "Sušice"),
    # Multi-word Czech cities
    ("Českých Budějovicích", "České Budějovice"),
    ("v Českých Budějovicích", "České Budějovice"),
    ("Hradci Králové", "Hradec Králové"),
    ("Karlových Varech", "Karlovy Vary"),
    ("v Karlových Varech", "Karlovy Vary"),
    ("Mladé Boleslavi", "Mladá Boleslav"),
    ("České Lípě", "Česká Lípa"),
    ("Novém Jičíně", "Nový Jičín"),
    ("Českém Těšíně", "Český Těšín"),
    ("Českém Krumlově", "Český Krumlov"),
    ("Havlíčkově Brodě", "Havlíčkův Brod"),
    ("Jindřichově Hradci", "Jindřichův Hradec"),
    ("Kutné Hoře", "Kutná Hora"),
    ("Mariánských Lázních", "Mariánské Lázně"),
    ("Františkových Lázních", "Františkovy Lázně"),
    ("Uherském Hradišti", "Uherské Hradiště"),
    ("Valašském Meziříčí", "Valašské Meziříčí"),
    ("Jablonci nad Nisou", "Jablonec nad Nisou"),
    ("Žďáru nad Sázavou", "Žďár nad Sázavou"),
    # European cities in Czech
    ("Vídni", "Vídeň"),
    ("ve Vídni", "Vídeň"),
    ("Berlíně", "Berlín"),
    ("Mnichově", "Mnichov"),
    ("Drážďanech", "Drážďany"),
    ("Paříži", "Paříž"),
    ("Římě", "Řím"),
    ("Londýně", "Londýn"),
    ("Varšavě", "Varšava"),
    ("Krakově", "Krakov"),
    ("Vratislavi", "Vratislav"),
    ("Gdaňsku", "Gdaňsk"),
    ("Kyjevě", "Kyjev"),
    ("Lvově", "Lvov"),
    ("Oděse", "Oděsa"),
    ("Charkově", "Charkov"),
    ("Bratislavě", "Bratislava"),
    ("Košicích", "Košice"),
    ("Žilině", "Žilina"),
    ("Nitře", "Nitra"),
    ("Trnavě", "Trnava"),
    ("Trenčíně", "Trenčín"),
    ("Prešově", "Prešov"),
    ("Banské Bystrici", "Banská Bystrica"),
    ("Budapešti", "Budapešť"),
    ("Bukurešti", "Bukurešť"),
    ("Sofii", "Sofie"),
    ("Záhřebu", "Záhřeb"),
    ("Lublani", "Lublaň"),
    ("Bělehradě", "Bělehrad"),
    ("Aténách", "Atény"),
    ("Lisabonu", "Lisabon"),
    ("Valencii", "Valencie"),
    ("Barceloně", "Barcelona"),
    ("Miláně", "Milán"),
    ("Benátkách", "Benátky"),
    ("Neapoli", "Neapol"),
    ("Florencii", "Florencie"),
    ("Curychu", "Curych"),
    ("Ženevě", "Ženeva"),
    ("Bruselu", "Brusel"),
    ("Kodani", "Kodaň"),
    ("Štrasburku", "Štrasburk"),
    ("Norimberku", "Norimberk"),
    ("Pasově", "Pasov"),
    ("Linci", "Linec"),
    ("Salcburku", "Salcburk"),
    ("Innsbrucku", "Innsbruck"),
    ("Hamburku", "Hamburk"),
]

LT_PAIRS: list[tuple[str, str]] = [
    ("Vilniuje", "Vilnius"),
    ("Vilniaus", "Vilnius"),
    ("iš Vilniaus", "Vilnius"),
    ("Kaune", "Kaunas"),
    ("Kauno", "Kaunas"),
    ("iš Kauno", "Kaunas"),
    ("Klaipėdoje", "Klaipėda"),
    ("Klaipėdos", "Klaipėda"),
    ("Šiauliuose", "Šiauliai"),
    ("Šiaulių", "Šiauliai"),
    ("Panevėžyje", "Panevėžys"),
    ("Panevėžio", "Panevėžys"),
    ("Alytuje", "Alytus"),
    ("Alytaus", "Alytus"),
    ("Marijampolėje", "Marijampolė"),
    ("Marijampolės", "Marijampolė"),
    ("Mažeikiuose", "Mažeikiai"),
    ("Jonavoje", "Jonava"),
    ("Utenoje", "Utena"),
    ("Kėdainiuose", "Kėdainiai"),
    ("Telšiuose", "Telšiai"),
    ("Tauragėje", "Tauragė"),
    ("Ukmergėje", "Ukmergė"),
    ("Visagine", "Visaginas"),
    ("Plungėje", "Plungė"),
    ("Kretingoje", "Kretinga"),
    ("Palangoje", "Palanga"),
    ("Radviliškyje", "Radviliškis"),
    ("Šilutėje", "Šilutė"),
    ("Gargžduose", "Gargždai"),
    ("Druskininkuose", "Druskininkai"),
    ("Rokiškyje", "Rokiškis"),
    ("Biržuose", "Biržai"),
    ("Elektrėnuose", "Elektrėnai"),
    ("Kuršėnuose", "Kuršėnai"),
    ("Garliavoje", "Garliava"),
    ("Vilkaviškyje", "Vilkaviškis"),
    ("Jurbarke", "Jurbarkas"),
    ("Raseiniuose", "Raseiniai"),
    ("Lentvaryje", "Lentvaris"),
    ("Anykščiuose", "Anykščiai"),
    ("Prienuose", "Prienai"),
    ("Joniškyje", "Joniškis"),
    ("Varėnoje", "Varėna"),
    ("Kelmėje", "Kelmė"),
    ("Kaišiadoryse", "Kaišiadorys"),
    ("Pasvalyje", "Pasvalys"),
    ("Kupiškyje", "Kupiškis"),
    ("Zarasuose", "Zarasai"),
    ("Skuode", "Skuodas"),
    ("Kazlų Rūdoje", "Kazlų Rūda"),
    ("Širvintose", "Širvintos"),
    ("Molėtuose", "Molėtai"),
    ("Švenčionėliuose", "Švenčionėliai"),
    ("Šakiuose", "Šakiai"),
    ("Šalčininkuose", "Šalčininkai"),
    ("Ignalinoje", "Ignalina"),
    ("Kybartuose", "Kybartai"),
    ("Pabradėje", "Pabradė"),
    ("Šilalėje", "Šilalė"),
    ("Pakruojyje", "Pakruojis"),
    ("Nemenčinėje", "Nemenčinė"),
    ("Trakuose", "Trakai"),
    ("Švenčionyse", "Švenčionys"),
    ("Vievyje", "Vievis"),
    ("Lazdijuose", "Lazdijai"),
    ("Kalvarijoje", "Kalvarija"),
    ("Rietave", "Rietavas"),
    ("Žiežmariuose", "Žiežmariai"),
    ("Eišiškėse", "Eišiškės"),
    ("Ariogaloje", "Ariogala"),
    ("Neringoje", "Neringa"),
    ("Birštone", "Birštonas"),
    ("Akmenėje", "Akmenė"),
    ("Naujojoje Akmenėje", "Naujoji Akmenė"),
    ("Ventoje", "Venta"),
    ("Viekšniuose", "Viekšniai"),
    ("Tytuvėnuose", "Tytuvėnai"),
    ("Užventyje", "Užventis"),
    # European cities in Lithuanian
    ("Varšuvoje", "Varšuva"),
    ("Krokuvoje", "Krokuva"),
    ("Vroclave", "Vroclavas"),
    ("Gdanske", "Gdanskas"),
    ("Rygoje", "Ryga"),
    ("Taline", "Talinas"),
    ("Kijeve", "Kijevas"),
    ("Lvive", "Lvivas"),
    ("Odesoje", "Odesa"),
    ("Charkive", "Charkivas"),
    ("Berlyne", "Berlynas"),
    ("Miunchene", "Miunchenas"),
    ("Paryžiuje", "Paryžius"),
    ("Romoje", "Roma"),
    ("Madride", "Madridas"),
    ("Barselonoje", "Barselona"),
    ("Valensijoje", "Valensija"),
    ("Londone", "Londonas"),
    ("Prahoje", "Praha"),
    ("Vienoje", "Viena"),
    ("Budapešte", "Budapeštas"),
    ("Bukarešte", "Bukareštas"),
    ("Atėnuose", "Atėnai"),
    ("Lisabonoje", "Lisabona"),
    ("Briuselyje", "Briuselis"),
    ("Amsterdame", "Amsterdamas"),
    ("Stokholme", "Stokholmas"),
    ("Kopenhagoje", "Kopenhaga"),
    ("Helsinkyje", "Helsinkis"),
    ("Osle", "Oslas"),
    ("Ciuriche", "Ciurichas"),
    ("Ženevoje", "Ženeva"),
    ("Milane", "Milanas"),
    ("Venecijoje", "Venecija"),
    ("Neapolyje", "Neapolis"),
    ("Florencijoje", "Florencija"),
    ("Bratislavoje", "Bratislava"),
    ("Liublianoje", "Liubliana"),
    ("Zagrebe", "Zagrebas"),
    ("Sofijoje", "Sofija"),
]

ALL_PAIRS: list[tuple[str, str, str]] = (
    [("uk", inf, nom) for inf, nom in UK_PAIRS]
    + [("pl", inf, nom) for inf, nom in PL_PAIRS]
    + [("cs", inf, nom) for inf, nom in CS_PAIRS]
    + [("lt", inf, nom) for inf, nom in LT_PAIRS]
)


def test_minimum_300_pairs_covered():
    assert len(ALL_PAIRS) >= 300
    assert len(UK_PAIRS) >= 100
    assert len(PL_PAIRS) >= 100
    assert len(CS_PAIRS) >= 100
    assert len(LT_PAIRS) >= 100


@pytest.mark.parametrize(("lang", "inflected", "expected"), ALL_PAIRS)
def test_inflected_pair_explicit_lang(lang: str, inflected: str, expected: str):
    assert city_cases.to_nominative(inflected, lang=lang, force=True) == expected


@pytest.mark.parametrize(
    ("lang", "inflected", "expected"),
    [
        (lang, inf, nom)
        for lang, inf, nom in ALL_PAIRS
        if inf not in {"Innsbrucku", "Hamburku", "Sofii"}
    ],
)
def test_inflected_pair_auto_detect(lang: str, inflected: str, expected: str):
    assert city_cases.to_nominative(inflected, lang=None, force=True) == expected


# ---------------------------------------------------------------------------
# Already-nominative identity checks (zero mangling)
# ---------------------------------------------------------------------------

NOMINATIVE_IDENTITIES: list[tuple[str | None, str]] = [
    ("uk", "Чернівці"),
    ("uk", "Суми"),
    ("uk", "Черкаси"),
    ("uk", "Сагунто"),
    ("uk", "Токіо"),
    ("uk", "Тбілісі"),
    ("uk", "Гельсінкі"),
    ("uk", "Аліканте"),
    ("uk", "Тампере"),
    ("uk", "Порту"),
    ("uk", "Баку"),
    ("uk", "Осло"),
    ("uk", "Київ"),
    ("uk", "Львів"),
    ("uk", "Одеса"),
    ("uk", "Валенсія"),
    ("uk", "Дніпро"),
    ("uk", "Рівне"),
    ("uk", "Запоріжжя"),
    ("pl", "Katowice"),
    ("pl", "Kielce"),
    ("pl", "Gliwice"),
    ("pl", "Opole"),
    ("pl", "Zabrze"),
    ("pl", "Zakopane"),
    ("pl", "Tychy"),
    ("pl", "Suwałki"),
    ("pl", "Wrocław"),
    ("pl", "Kraków"),
    ("pl", "Gdańsk"),
    ("pl", "Łódź"),
    ("pl", "Poznań"),
    ("pl", "Bielsko-Biała"),
    ("cs", "Praha"),
    ("cs", "Brno"),
    ("cs", "Ostrava"),
    ("cs", "Plzeň"),
    ("cs", "Olomouc"),
    ("cs", "Teplice"),
    ("cs", "Pardubice"),
    ("cs", "Karlovy Vary"),
    ("cs", "České Budějovice"),
    ("cs", "Ústí nad Labem"),
    ("lt", "Vilnius"),
    ("lt", "Kaunas"),
    ("lt", "Klaipėda"),
    ("lt", "Šiauliai"),
    ("lt", "Panevėžys"),
    ("lt", "Marijampolė"),
    ("lt", "Alytus"),
    ("lt", "Naujoji Akmenė"),
    (None, "Valencia"),
    (None, "València"),
    (None, "Barcelona"),
    (None, "Madrid"),
    (None, "Córdoba"),
    (None, "Sevilla"),
    (None, "Málaga"),
    (None, "Sagunto"),
    (None, "Brest"),
    (None, "Rome"),
    (None, "Nice"),
    (None, "Lille"),
    (None, "Tampere"),
    (None, "Marseille"),
    (None, "Florence"),
    (None, "Venice"),
    (None, "Cologne"),
    (None, "Prague"),
    (None, "Warsaw"),
]


@pytest.mark.parametrize(("lang", "city"), NOMINATIVE_IDENTITIES)
def test_already_nominative_not_mangled(lang: str | None, city: str):
    assert city_cases.to_nominative(city, lang=lang, force=True) == city
    assert city_cases.to_nominative(city, lang=None, force=True) == city


# ---------------------------------------------------------------------------
# Case preservation, punctuation, locale strings, and flag gating
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("raw", "lang", "expected"),
    [
        ("львові", "uk", "львів"),
        ("ЛЬВОВІ", "uk", "ЛЬВІВ"),
        ("Львові?", "uk", "Львів"),
        ("  у Львові!  ", "uk", "Львів"),
        ("krakowie", "pl", "kraków"),
        ("KRAKOWIE", "pl", "KRAKÓW"),
        ("praze", "cs", "praha"),
        ("PRAZE", "cs", "PRAHA"),
        ("vilniuje", "lt", "vilnius"),
        ("VILNIUJE", "lt", "VILNIUS"),
        ("Києві", "uk_UA.UTF-8", "Київ"),
        ("Krakowie", "pl-PL", "Kraków"),
        ("Brně", "cs_CZ", "Brno"),
        ("Vilniuje", "lt_LT", "Vilnius"),
    ],
)
def test_case_punctuation_and_locale_codes(raw: str, lang: str, expected: str):
    assert city_cases.to_nominative(raw, lang=lang, force=True) == expected


def test_flag_is_off_by_default():
    assert city_cases.enabled({}) is False
    assert city_cases.to_nominative("Львові", env={}) == "Львові"
    assert city_cases.to_nominative("Krakowie", env={"GLOXI_CITY_CASES": "0"}) == "Krakowie"
    assert city_cases.to_nominative("Praze", env={"GLOXI_CITY_CASES": "false"}) == "Praze"
    assert city_cases.to_nominative("Vilniuje", env={"GLOXI_CITY_CASES": "invalid"}) == "Vilniuje"


@pytest.mark.parametrize("val", ["1", "true", "TRUE", "yes", "on", " 1 "])
def test_flag_truthy_values_enable_normalization(val: str):
    env = {city_cases.FLAG_ENV: val}
    assert city_cases.enabled(env) is True
    assert city_cases.to_nominative("у Львові", env=env) == "Львів"


@pytest.mark.parametrize("lang", ["en", "es", "ca", "ca@valencia", "de", "fr", "it", "pt", "ro"])
def test_unsupported_explicit_lang_passes_through_unchanged(lang: str):
    assert city_cases.to_nominative("Krakowie", lang=lang, force=True) == "Krakowie"
    assert city_cases.to_nominative("Valencia", lang=lang, force=True) == "Valencia"


def test_explicit_lt_bare_e_rule_and_cs_override():
    # Generic synthetic Lithuanian -e -> -as only under explicit lang="lt"
    assert city_cases.to_nominative("Tauragname", lang="lt", force=True) == "Tauragnamas"
    assert city_cases.to_nominative("Tauragname", lang=None, force=True) == "Tauragname"
    # Czech-specific override for Hamburgu
    assert city_cases.to_nominative("Hamburgu", lang="cs", force=True) == "Hamburk"
    assert city_cases.to_nominative("Hamburgu", lang="pl", force=True) == "Hamburg"
    assert city_cases.to_nominative("Sofii", lang="cs", force=True) == "Sofie"
    assert city_cases.to_nominative("Sofii", lang="pl", force=True) == "Sofia"


# ---------------------------------------------------------------------------
# Adversarial, malformed, oversized, and BiDi inputs
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "bad_input",
    [
        "",
        "   ",
        "...",
        "у",
        "w",
        "v",
        "а" * city_cases.MAX_INPUT_LEN + "ії",
        "у один два три чотири п'ять шість сім Валенсії",
        "../Валенсії",
        "\u202eЛьвові",
        "\u2066Krakowie\u2069",
        "\u200fVilniuje",
        "Львові\x00",
        "Львові\nКиїв",
        "../etc/passwd",
        "Київ123",
        "Krakowie; rm -rf /",
    ],
)
def test_adversarial_and_oversized_inputs_returned_unchanged(bad_input: str):
    assert city_cases.to_nominative(bad_input, force=True) == bad_input


def test_non_string_input_returns_empty_string():
    assert city_cases.to_nominative(None, force=True) == ""  # type: ignore[arg-type]
    assert city_cases.to_nominative(12345, force=True) == ""  # type: ignore[arg-type]


# ---------------------------------------------------------------------------
# Integration with weather_cities_corpus.toml + internal consistency + AST audit
# ---------------------------------------------------------------------------


def test_weather_cities_corpus_all_inflections():
    data = tomllib.loads(CORPUS_PATH.read_text(encoding="utf-8"))
    inflections = data["inflection"]
    assert len(inflections) >= 48
    for entry in inflections:
        assert (
            city_cases.to_nominative(entry["inflected"], lang=entry["lang"], force=True)
            == entry["nominative"]
        )
        assert (
            city_cases.to_nominative(entry["inflected"], lang=None, force=True)
            == (entry["nominative"])
        )


def test_no_conflicting_latin_exception_keys():
    tables = (city_cases._EXCEPTIONS_PL, city_cases._EXCEPTIONS_CS, city_cases._EXCEPTIONS_LT)
    seen: dict[str, str] = {}
    for table in tables:
        for key, val in table.items():
            if key in seen:
                assert seen[key] == val, f"Conflicting key {key!r}: {seen[key]!r} vs {val!r}"
            seen[key] = val


def test_module_is_strictly_offline_stdlib_only():
    tree = ast.parse(MODULE_PATH.read_text(encoding="utf-8"))
    forbidden = {
        "socket",
        "urllib",
        "http",
        "httpx",
        "requests",
        "subprocess",
        "ssl",
        "ftplib",
        "smtplib",
        "ctypes",
    }
    imported: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                imported.add(alias.name.split(".")[0])
        elif isinstance(node, ast.ImportFrom) and node.module:
            imported.add(node.module.split(".")[0])
    assert imported.isdisjoint(forbidden)
    for mod in imported:
        assert mod in sys.stdlib_module_names


# ---------------------------------------------------------------------------
# CLI tests (exit codes 0 / 1 / 2 and size limits)
# ---------------------------------------------------------------------------


def test_cli_disabled_by_default(monkeypatch: pytest.MonkeyPatch, capsys):
    monkeypatch.delenv(city_cases.FLAG_ENV, raising=False)
    rc = city_cases.main(["Львові"])
    assert rc == 1
    assert "disabled" in capsys.readouterr().err.lower()


def test_cli_enable_flag_and_json_output(monkeypatch: pytest.MonkeyPatch, capsys):
    monkeypatch.delenv(city_cases.FLAG_ENV, raising=False)
    rc = city_cases.main(["--enable", "--json", "у Львові", "we Wrocławiu", "v Praze", "Vilniuje"])
    assert rc == 0
    payload = json.loads(capsys.readouterr().out)
    assert [row["nominative"] for row in payload] == ["Львів", "Wrocław", "Praha", "Vilnius"]


def test_cli_env_flag_plain_output(monkeypatch: pytest.MonkeyPatch, capsys):
    monkeypatch.setenv(city_cases.FLAG_ENV, "1")
    rc = city_cases.main(["--lang", "lt", "Klaipėdoje"])
    assert rc == 0
    assert capsys.readouterr().out.strip() == "Klaipėda"


def test_cli_stdin_and_limits(monkeypatch: pytest.MonkeyPatch, capsys):
    monkeypatch.setenv(city_cases.FLAG_ENV, "1")
    fake_stdin = io.TextIOWrapper(io.BytesIO("Києві\nKrakowie\n".encode()))
    monkeypatch.setattr(sys, "stdin", fake_stdin)
    assert city_cases.main(["--stdin"]) == 0
    assert capsys.readouterr().out.splitlines() == ["Київ", "Kraków"]

    oversized = io.TextIOWrapper(io.BytesIO(b"a" * (city_cases.MAX_STDIN_BYTES + 10)))
    monkeypatch.setattr(sys, "stdin", oversized)
    assert city_cases.main(["--stdin"]) == 2
    assert "limit" in capsys.readouterr().err.lower()

    bad_utf8 = io.TextIOWrapper(io.BytesIO(b"\xff\xfe"))
    monkeypatch.setattr(sys, "stdin", bad_utf8)
    assert city_cases.main(["--stdin"]) == 2


def test_cli_usage_and_input_errors(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv(city_cases.FLAG_ENV, "1")
    assert city_cases.main([]) == 2
    assert city_cases.main(["--lang", "xx", "Києві"]) == 2
    assert city_cases.main(["x" * (city_cases.MAX_INPUT_LEN + 1)]) == 2
    assert city_cases.main(["--unknown-option"]) == 2
    assert city_cases.main(["--help"]) == 0
