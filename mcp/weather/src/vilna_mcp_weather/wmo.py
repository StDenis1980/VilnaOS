# SPDX-License-Identifier: Apache-2.0
"""Short natural descriptions of the WMO weather codes Open-Meteo returns.

The English description is the gettext key. Translations for the fifteen
languages of Vilna live here so a caller can show a phrase without the
network and without inventing a meaning for an unknown code.

The codes are the official Open-Meteo WMO interpretation list (0–99 with
gaps), including 97 (heavy thunderstorm), which the public documentation
lists as of 2026-12-05.
"""

from __future__ import annotations

import math
from dataclasses import dataclass

LANGUAGES: tuple[str, ...] = (
    "uk",
    "en",
    "es",
    "pl",
    "de",
    "fr",
    "it",
    "ro",
    "cs",
    "lt",
    "ca",
    "ca@valencia",
    "gl",
    "eu",
    "pt",
)

UNKNOWN = "unknown"
LIGHT = "light"
MODERATE = "moderate"
HEAVY = "heavy"
INTENSITIES: tuple[str, ...] = (LIGHT, MODERATE, HEAVY)

# Official Open-Meteo weather_code values: English gettext key and the
# intensity the code itself carries, or None when it does not.
_CODES: dict[int, tuple[str, str | None]] = {
    0: ("Clear", None),
    1: ("Mainly clear", None),
    2: ("Partly cloudy", None),
    3: ("Overcast", None),
    45: ("Fog", None),
    48: ("Freezing fog", None),
    51: ("Light drizzle", "light"),
    53: ("Moderate drizzle", "moderate"),
    55: ("Heavy drizzle", "heavy"),
    56: ("Light freezing drizzle", "light"),
    57: ("Heavy freezing drizzle", "heavy"),
    61: ("Light rain", "light"),
    63: ("Moderate rain", "moderate"),
    65: ("Heavy rain", "heavy"),
    66: ("Light freezing rain", "light"),
    67: ("Heavy freezing rain", "heavy"),
    71: ("Light snow", "light"),
    73: ("Moderate snow", "moderate"),
    75: ("Heavy snow", "heavy"),
    77: ("Snow grains", None),
    80: ("Light rain showers", "light"),
    81: ("Moderate rain showers", "moderate"),
    82: ("Downpour", "heavy"),
    85: ("Light snow showers", "light"),
    86: ("Heavy snow showers", "heavy"),
    95: ("Thunderstorm", None),
    96: ("Thunderstorm with hail", "light"),
    97: ("Heavy thunderstorm", "heavy"),
    99: ("Thunderstorm with heavy hail", "heavy"),
}

CODES: tuple[int, ...] = tuple(_CODES)

# English key -> phrase in each language, including UNKNOWN and intensities.
_TEXT: dict[str, dict[str, str]] = {
    "uk": {
        "Clear": "Ясно",
        "Mainly clear": "Майже ясно",
        "Partly cloudy": "Мінлива хмарність",
        "Overcast": "Хмарно",
        "Fog": "Туман",
        "Freezing fog": "Туман з памороззю",
        "Light drizzle": "Слабка мряка",
        "Moderate drizzle": "Помірна мряка",
        "Heavy drizzle": "Сильна мряка",
        "Light freezing drizzle": "Слабка крижана мряка",
        "Heavy freezing drizzle": "Сильна крижана мряка",
        "Light rain": "Слабкий дощ",
        "Moderate rain": "Помірний дощ",
        "Heavy rain": "Сильний дощ",
        "Light freezing rain": "Слабкий крижаний дощ",
        "Heavy freezing rain": "Сильний крижаний дощ",
        "Light snow": "Слабкий сніг",
        "Moderate snow": "Помірний сніг",
        "Heavy snow": "Сильний сніг",
        "Snow grains": "Снігова крупа",
        "Light rain showers": "Слабкі зливи",
        "Moderate rain showers": "Помірні зливи",
        "Downpour": "Злива",
        "Light snow showers": "Слабкі снігові зливи",
        "Heavy snow showers": "Сильні снігові зливи",
        "Thunderstorm": "Гроза",
        "Thunderstorm with hail": "Гроза з градом",
        "Heavy thunderstorm": "Сильна гроза",
        "Thunderstorm with heavy hail": "Гроза з сильним градом",
        "unknown": "невідомо",
        "light": "слабкий",
        "moderate": "помірний",
        "heavy": "сильний",
    },
    "en": {
        "Clear": "Clear",
        "Mainly clear": "Mainly clear",
        "Partly cloudy": "Partly cloudy",
        "Overcast": "Overcast",
        "Fog": "Fog",
        "Freezing fog": "Freezing fog",
        "Light drizzle": "Light drizzle",
        "Moderate drizzle": "Moderate drizzle",
        "Heavy drizzle": "Heavy drizzle",
        "Light freezing drizzle": "Light freezing drizzle",
        "Heavy freezing drizzle": "Heavy freezing drizzle",
        "Light rain": "Light rain",
        "Moderate rain": "Moderate rain",
        "Heavy rain": "Heavy rain",
        "Light freezing rain": "Light freezing rain",
        "Heavy freezing rain": "Heavy freezing rain",
        "Light snow": "Light snow",
        "Moderate snow": "Moderate snow",
        "Heavy snow": "Heavy snow",
        "Snow grains": "Snow grains",
        "Light rain showers": "Light rain showers",
        "Moderate rain showers": "Moderate rain showers",
        "Downpour": "Downpour",
        "Light snow showers": "Light snow showers",
        "Heavy snow showers": "Heavy snow showers",
        "Thunderstorm": "Thunderstorm",
        "Thunderstorm with hail": "Thunderstorm with hail",
        "Heavy thunderstorm": "Heavy thunderstorm",
        "Thunderstorm with heavy hail": "Thunderstorm with heavy hail",
        "unknown": "unknown",
        "light": "light",
        "moderate": "moderate",
        "heavy": "heavy",
    },
    "es": {
        "Clear": "Despejado",
        "Mainly clear": "Mayormente despejado",
        "Partly cloudy": "Parcialmente nublado",
        "Overcast": "Nublado",
        "Fog": "Niebla",
        "Freezing fog": "Niebla helada",
        "Light drizzle": "Llovizna débil",
        "Moderate drizzle": "Llovizna moderada",
        "Heavy drizzle": "Llovizna fuerte",
        "Light freezing drizzle": "Llovizna helada débil",
        "Heavy freezing drizzle": "Llovizna helada fuerte",
        "Light rain": "Lluvia débil",
        "Moderate rain": "Lluvia moderada",
        "Heavy rain": "Lluvia fuerte",
        "Light freezing rain": "Lluvia helada débil",
        "Heavy freezing rain": "Lluvia helada fuerte",
        "Light snow": "Nieve débil",
        "Moderate snow": "Nieve moderada",
        "Heavy snow": "Nieve fuerte",
        "Snow grains": "Gránulos de nieve",
        "Light rain showers": "Chubascos débiles",
        "Moderate rain showers": "Chubascos moderados",
        "Downpour": "Chaparrón",
        "Light snow showers": "Chubascos de nieve débiles",
        "Heavy snow showers": "Chubascos de nieve fuertes",
        "Thunderstorm": "Tormenta",
        "Thunderstorm with hail": "Tormenta con granizo",
        "Heavy thunderstorm": "Tormenta fuerte",
        "Thunderstorm with heavy hail": "Tormenta con granizo fuerte",
        "unknown": "desconocido",
        "light": "débil",
        "moderate": "moderado",
        "heavy": "fuerte",
    },
    "pl": {
        "Clear": "Bezchmurnie",
        "Mainly clear": "Prawie bezchmurnie",
        "Partly cloudy": "Częściowe zachmurzenie",
        "Overcast": "Pochmurno",
        "Fog": "Mgła",
        "Freezing fog": "Marznąca mgła",
        "Light drizzle": "Słaba mżawka",
        "Moderate drizzle": "Umiarkowana mżawka",
        "Heavy drizzle": "Silna mżawka",
        "Light freezing drizzle": "Słaba marznąca mżawka",
        "Heavy freezing drizzle": "Silna marznąca mżawka",
        "Light rain": "Słaby deszcz",
        "Moderate rain": "Umiarkowany deszcz",
        "Heavy rain": "Silny deszcz",
        "Light freezing rain": "Słaby marznący deszcz",
        "Heavy freezing rain": "Silny marznący deszcz",
        "Light snow": "Słaby śnieg",
        "Moderate snow": "Umiarkowany śnieg",
        "Heavy snow": "Silny śnieg",
        "Snow grains": "Ziarna śniegu",
        "Light rain showers": "Słabe przelotne deszcze",
        "Moderate rain showers": "Umiarkowane przelotne deszcze",
        "Downpour": "Ulewa",
        "Light snow showers": "Słabe przelotne opady śniegu",
        "Heavy snow showers": "Silne przelotne opady śniegu",
        "Thunderstorm": "Burza",
        "Thunderstorm with hail": "Burza z gradem",
        "Heavy thunderstorm": "Silna burza",
        "Thunderstorm with heavy hail": "Burza z silnym gradem",
        "unknown": "nieznane",
        "light": "słaby",
        "moderate": "umiarkowany",
        "heavy": "silny",
    },
    "de": {
        "Clear": "Klar",
        "Mainly clear": "Meist klar",
        "Partly cloudy": "Teilweise bewölkt",
        "Overcast": "Bedeckt",
        "Fog": "Nebel",
        "Freezing fog": "Reifnebel",
        "Light drizzle": "Leichter Nieselregen",
        "Moderate drizzle": "Mäßiger Nieselregen",
        "Heavy drizzle": "Starker Nieselregen",
        "Light freezing drizzle": "Leichter gefrierender Nieselregen",
        "Heavy freezing drizzle": "Starker gefrierender Nieselregen",
        "Light rain": "Leichter Regen",
        "Moderate rain": "Mäßiger Regen",
        "Heavy rain": "Starker Regen",
        "Light freezing rain": "Leichter gefrierender Regen",
        "Heavy freezing rain": "Starker gefrierender Regen",
        "Light snow": "Leichter Schnee",
        "Moderate snow": "Mäßiger Schnee",
        "Heavy snow": "Starker Schnee",
        "Snow grains": "Schneegriesel",
        "Light rain showers": "Leichte Regenschauer",
        "Moderate rain showers": "Mäßige Regenschauer",
        "Downpour": "Platzregen",
        "Light snow showers": "Leichte Schneeschauer",
        "Heavy snow showers": "Starke Schneeschauer",
        "Thunderstorm": "Gewitter",
        "Thunderstorm with hail": "Gewitter mit Hagel",
        "Heavy thunderstorm": "Starkes Gewitter",
        "Thunderstorm with heavy hail": "Gewitter mit starkem Hagel",
        "unknown": "unbekannt",
        "light": "leicht",
        "moderate": "mäßig",
        "heavy": "stark",
    },
    "fr": {
        "Clear": "Ciel clair",
        "Mainly clear": "Principalement clair",
        "Partly cloudy": "Partiellement nuageux",
        "Overcast": "Couvert",
        "Fog": "Brouillard",
        "Freezing fog": "Brouillard givrant",
        "Light drizzle": "Bruine faible",
        "Moderate drizzle": "Bruine modérée",
        "Heavy drizzle": "Bruine forte",
        "Light freezing drizzle": "Bruine verglaçante faible",
        "Heavy freezing drizzle": "Bruine verglaçante forte",
        "Light rain": "Pluie faible",
        "Moderate rain": "Pluie modérée",
        "Heavy rain": "Pluie forte",
        "Light freezing rain": "Pluie verglaçante faible",
        "Heavy freezing rain": "Pluie verglaçante forte",
        "Light snow": "Neige faible",
        "Moderate snow": "Neige modérée",
        "Heavy snow": "Neige forte",
        "Snow grains": "Neige en grains",
        "Light rain showers": "Averses faibles",
        "Moderate rain showers": "Averses modérées",
        "Downpour": "Averse violente",
        "Light snow showers": "Averses de neige faibles",
        "Heavy snow showers": "Averses de neige fortes",
        "Thunderstorm": "Orage",
        "Thunderstorm with hail": "Orage avec grêle",
        "Heavy thunderstorm": "Orage fort",
        "Thunderstorm with heavy hail": "Orage avec forte grêle",
        "unknown": "inconnu",
        "light": "faible",
        "moderate": "modéré",
        "heavy": "fort",
    },
    "it": {
        "Clear": "Sereno",
        "Mainly clear": "Prevalentemente sereno",
        "Partly cloudy": "Parzialmente nuvoloso",
        "Overcast": "Coperto",
        "Fog": "Nebbia",
        "Freezing fog": "Nebbia congelante",
        "Light drizzle": "Pioggerella debole",
        "Moderate drizzle": "Pioggerella moderata",
        "Heavy drizzle": "Pioggerella forte",
        "Light freezing drizzle": "Pioggerella gelata debole",
        "Heavy freezing drizzle": "Pioggerella gelata forte",
        "Light rain": "Pioggia debole",
        "Moderate rain": "Pioggia moderata",
        "Heavy rain": "Pioggia forte",
        "Light freezing rain": "Pioggia gelata debole",
        "Heavy freezing rain": "Pioggia gelata forte",
        "Light snow": "Neve debole",
        "Moderate snow": "Neve moderata",
        "Heavy snow": "Neve forte",
        "Snow grains": "Granuli di neve",
        "Light rain showers": "Rovesci deboli",
        "Moderate rain showers": "Rovesci moderati",
        "Downpour": "Acquazzone",
        "Light snow showers": "Rovesci di neve deboli",
        "Heavy snow showers": "Rovesci di neve forti",
        "Thunderstorm": "Temporale",
        "Thunderstorm with hail": "Temporale con grandine",
        "Heavy thunderstorm": "Temporale forte",
        "Thunderstorm with heavy hail": "Temporale con grandine forte",
        "unknown": "sconosciuto",
        "light": "debole",
        "moderate": "moderato",
        "heavy": "forte",
    },
    "ro": {
        "Clear": "Senin",
        "Mainly clear": "Predominant senin",
        "Partly cloudy": "Parțial noros",
        "Overcast": "Înnorat",
        "Fog": "Ceață",
        "Freezing fog": "Ceață înghețată",
        "Light drizzle": "Burniță slabă",
        "Moderate drizzle": "Burniță moderată",
        "Heavy drizzle": "Burniță puternică",
        "Light freezing drizzle": "Burniță înghețată slabă",
        "Heavy freezing drizzle": "Burniță înghețată puternică",
        "Light rain": "Ploaie slabă",
        "Moderate rain": "Ploaie moderată",
        "Heavy rain": "Ploaie puternică",
        "Light freezing rain": "Ploaie înghețată slabă",
        "Heavy freezing rain": "Ploaie înghețată puternică",
        "Light snow": "Ninsoare slabă",
        "Moderate snow": "Ninsoare moderată",
        "Heavy snow": "Ninsoare puternică",
        "Snow grains": "Grăunțe de zăpadă",
        "Light rain showers": "Averse slabe",
        "Moderate rain showers": "Averse moderate",
        "Downpour": "Ploaie torențială",
        "Light snow showers": "Averse de zăpadă slabe",
        "Heavy snow showers": "Averse de zăpadă puternice",
        "Thunderstorm": "Furtună",
        "Thunderstorm with hail": "Furtună cu grindină",
        "Heavy thunderstorm": "Furtună puternică",
        "Thunderstorm with heavy hail": "Furtună cu grindină puternică",
        "unknown": "necunoscut",
        "light": "slab",
        "moderate": "moderat",
        "heavy": "puternic",
    },
    "cs": {
        "Clear": "Jasno",
        "Mainly clear": "Skoro jasno",
        "Partly cloudy": "Polojasno",
        "Overcast": "Zataženo",
        "Fog": "Mlha",
        "Freezing fog": "Mrznoucí mlha",
        "Light drizzle": "Slabé mrholení",
        "Moderate drizzle": "Mírné mrholení",
        "Heavy drizzle": "Silné mrholení",
        "Light freezing drizzle": "Slabé mrznoucí mrholení",
        "Heavy freezing drizzle": "Silné mrznoucí mrholení",
        "Light rain": "Slabý déšť",
        "Moderate rain": "Mírný déšť",
        "Heavy rain": "Silný déšť",
        "Light freezing rain": "Slabý mrznoucí déšť",
        "Heavy freezing rain": "Silný mrznoucí déšť",
        "Light snow": "Slabé sněžení",
        "Moderate snow": "Mírné sněžení",
        "Heavy snow": "Silné sněžení",
        "Snow grains": "Sněhová zrna",
        "Light rain showers": "Slabé dešťové přeháňky",
        "Moderate rain showers": "Mírné dešťové přeháňky",
        "Downpour": "Liják",
        "Light snow showers": "Slabé sněhové přeháňky",
        "Heavy snow showers": "Silné sněhové přeháňky",
        "Thunderstorm": "Bouřka",
        "Thunderstorm with hail": "Bouřka s kroupami",
        "Heavy thunderstorm": "Silná bouřka",
        "Thunderstorm with heavy hail": "Bouřka se silnými kroupami",
        "unknown": "neznámé",
        "light": "slabý",
        "moderate": "mírný",
        "heavy": "silný",
    },
    "lt": {
        "Clear": "Giedra",
        "Mainly clear": "Beveik giedra",
        "Partly cloudy": "Debesuota su pragiedruliais",
        "Overcast": "Debesuota",
        "Fog": "Rūkas",
        "Freezing fog": "Šerkšno rūkas",
        "Light drizzle": "Silpna dulksna",
        "Moderate drizzle": "Vidutinė dulksna",
        "Heavy drizzle": "Stipri dulksna",
        "Light freezing drizzle": "Silpna šąlanti dulksna",
        "Heavy freezing drizzle": "Stipri šąlanti dulksna",
        "Light rain": "Silpnas lietus",
        "Moderate rain": "Vidutinis lietus",
        "Heavy rain": "Stiprus lietus",
        "Light freezing rain": "Silpnas šąlantis lietus",
        "Heavy freezing rain": "Stiprus šąlantis lietus",
        "Light snow": "Silpnas sniegas",
        "Moderate snow": "Vidutinis sniegas",
        "Heavy snow": "Stiprus sniegas",
        "Snow grains": "Sniego kruopelės",
        "Light rain showers": "Silpna liūtis",
        "Moderate rain showers": "Vidutinė liūtis",
        "Downpour": "Smarki liūtis",
        "Light snow showers": "Silpna sniego liūtis",
        "Heavy snow showers": "Stipri sniego liūtis",
        "Thunderstorm": "Perkūnija",
        "Thunderstorm with hail": "Perkūnija su kruša",
        "Heavy thunderstorm": "Stipri perkūnija",
        "Thunderstorm with heavy hail": "Perkūnija su stipria kruša",
        "unknown": "nežinoma",
        "light": "silpnas",
        "moderate": "vidutinis",
        "heavy": "stiprus",
    },
    "ca": {
        "Clear": "Serè",
        "Mainly clear": "Majoritàriament serè",
        "Partly cloudy": "Parcialment ennuvolat",
        "Overcast": "Ennuvolat",
        "Fog": "Boira",
        "Freezing fog": "Boira gebradora",
        "Light drizzle": "Plugim feble",
        "Moderate drizzle": "Plugim moderat",
        "Heavy drizzle": "Plugim fort",
        "Light freezing drizzle": "Plugim glaçat feble",
        "Heavy freezing drizzle": "Plugim glaçat fort",
        "Light rain": "Pluja feble",
        "Moderate rain": "Pluja moderada",
        "Heavy rain": "Pluja forta",
        "Light freezing rain": "Pluja glaçada feble",
        "Heavy freezing rain": "Pluja glaçada forta",
        "Light snow": "Neu feble",
        "Moderate snow": "Neu moderada",
        "Heavy snow": "Neu forta",
        "Snow grains": "Neu granulada",
        "Light rain showers": "Ruixats febles",
        "Moderate rain showers": "Ruixats moderats",
        "Downpour": "Aiguat",
        "Light snow showers": "Ruixats de neu febles",
        "Heavy snow showers": "Ruixats de neu forts",
        "Thunderstorm": "Tempesta",
        "Thunderstorm with hail": "Tempesta amb calamarsa",
        "Heavy thunderstorm": "Tempesta forta",
        "Thunderstorm with heavy hail": "Tempesta amb calamarsa forta",
        "unknown": "desconegut",
        "light": "feble",
        "moderate": "moderat",
        "heavy": "fort",
    },
    "ca@valencia": {
        "Clear": "Seré",
        "Mainly clear": "Majoritàriament seré",
        "Partly cloudy": "Parcialment nuvolat",
        "Overcast": "Nuvolat",
        "Fog": "Boira",
        "Freezing fog": "Boira glaçant",
        "Light drizzle": "Ruixim feble",
        "Moderate drizzle": "Ruixim moderat",
        "Heavy drizzle": "Ruixim fort",
        "Light freezing drizzle": "Ruixim glaçat feble",
        "Heavy freezing drizzle": "Ruixim glaçat fort",
        "Light rain": "Pluja feble",
        "Moderate rain": "Pluja moderada",
        "Heavy rain": "Pluja forta",
        "Light freezing rain": "Pluja glaçada feble",
        "Heavy freezing rain": "Pluja glaçada forta",
        "Light snow": "Neu feble",
        "Moderate snow": "Neu moderada",
        "Heavy snow": "Neu forta",
        "Snow grains": "Neu granulada",
        "Light rain showers": "Ruixats febles",
        "Moderate rain showers": "Ruixats moderats",
        "Downpour": "Xàfec",
        "Light snow showers": "Ruixats de neu febles",
        "Heavy snow showers": "Ruixats de neu forts",
        "Thunderstorm": "Tempesta",
        "Thunderstorm with hail": "Tempesta amb calamarsa",
        "Heavy thunderstorm": "Tempesta forta",
        "Thunderstorm with heavy hail": "Tempesta amb calamarsa forta",
        "unknown": "desconegut",
        "light": "feble",
        "moderate": "moderat",
        "heavy": "fort",
    },
    "gl": {
        "Clear": "Despexado",
        "Mainly clear": "Maiormente despexado",
        "Partly cloudy": "Parcialmente nubrado",
        "Overcast": "Nubrado",
        "Fog": "Néboa",
        "Freezing fog": "Néboa xeada",
        "Light drizzle": "Orballo feble",
        "Moderate drizzle": "Orballo moderado",
        "Heavy drizzle": "Orballo forte",
        "Light freezing drizzle": "Orballo xeado feble",
        "Heavy freezing drizzle": "Orballo xeado forte",
        "Light rain": "Chuvia feble",
        "Moderate rain": "Chuvia moderada",
        "Heavy rain": "Chuvia forte",
        "Light freezing rain": "Chuvia xeada feble",
        "Heavy freezing rain": "Chuvia xeada forte",
        "Light snow": "Neve feble",
        "Moderate snow": "Neve moderada",
        "Heavy snow": "Neve forte",
        "Snow grains": "Gránulos de neve",
        "Light rain showers": "Chuvascadas febles",
        "Moderate rain showers": "Chuvascadas moderadas",
        "Downpour": "Augaceiro",
        "Light snow showers": "Chuvascadas de neve febles",
        "Heavy snow showers": "Chuvascadas de neve fortes",
        "Thunderstorm": "Treboada",
        "Thunderstorm with hail": "Treboada con granizo",
        "Heavy thunderstorm": "Treboada forte",
        "Thunderstorm with heavy hail": "Treboada con granizo forte",
        "unknown": "descoñecido",
        "light": "feble",
        "moderate": "moderado",
        "heavy": "forte",
    },
    "eu": {
        "Clear": "Oskarbi",
        "Mainly clear": "Gehienbat oskarbi",
        "Partly cloudy": "Hodei-tarteak",
        "Overcast": "Estalia",
        "Fog": "Lainoa",
        "Freezing fog": "Izozte-lainoa",
        "Light drizzle": "Zirimiri arina",
        "Moderate drizzle": "Zirimiri ertaina",
        "Heavy drizzle": "Zirimiri indartsua",
        "Light freezing drizzle": "Zirimiri izoztu arina",
        "Heavy freezing drizzle": "Zirimiri izoztu indartsua",
        "Light rain": "Euri arina",
        "Moderate rain": "Euri ertaina",
        "Heavy rain": "Euri indartsua",
        "Light freezing rain": "Euri izoztu arina",
        "Heavy freezing rain": "Euri izoztu indartsua",
        "Light snow": "Elur arina",
        "Moderate snow": "Elur ertaina",
        "Heavy snow": "Elur indartsua",
        "Snow grains": "Elur-aleak",
        "Light rain showers": "Euri-zaparrada arina",
        "Moderate rain showers": "Euri-zaparrada ertaina",
        "Downpour": "Zaparrada",
        "Light snow showers": "Elur-zaparrada arina",
        "Heavy snow showers": "Elur-zaparrada indartsua",
        "Thunderstorm": "Trumoi-ekaitza",
        "Thunderstorm with hail": "Trumoi-ekaitza txingorrarekin",
        "Heavy thunderstorm": "Trumoi-ekaitza indartsua",
        "Thunderstorm with heavy hail": "Trumoi-ekaitza txingor indartsuarekin",
        "unknown": "ezezaguna",
        "light": "arina",
        "moderate": "ertaina",
        "heavy": "indartsua",
    },
    "pt": {
        "Clear": "Céu limpo",
        "Mainly clear": "Predominantemente limpo",
        "Partly cloudy": "Parcialmente nublado",
        "Overcast": "Encoberto",
        "Fog": "Nevoeiro",
        "Freezing fog": "Nevoeiro gelado",
        "Light drizzle": "Chuvisco fraco",
        "Moderate drizzle": "Chuvisco moderado",
        "Heavy drizzle": "Chuvisco forte",
        "Light freezing drizzle": "Chuvisco gelado fraco",
        "Heavy freezing drizzle": "Chuvisco gelado forte",
        "Light rain": "Chuva fraca",
        "Moderate rain": "Chuva moderada",
        "Heavy rain": "Chuva forte",
        "Light freezing rain": "Chuva gelada fraca",
        "Heavy freezing rain": "Chuva gelada forte",
        "Light snow": "Neve fraca",
        "Moderate snow": "Neve moderada",
        "Heavy snow": "Neve forte",
        "Snow grains": "Grãos de neve",
        "Light rain showers": "Aguaceiros fracos",
        "Moderate rain showers": "Aguaceiros moderados",
        "Downpour": "Aguaceiro forte",
        "Light snow showers": "Aguaceiros de neve fracos",
        "Heavy snow showers": "Aguaceiros de neve fortes",
        "Thunderstorm": "Trovoada",
        "Thunderstorm with hail": "Trovoada com granizo",
        "Heavy thunderstorm": "Trovoada forte",
        "Thunderstorm with heavy hail": "Trovoada com granizo forte",
        "unknown": "desconhecido",
        "light": "fraco",
        "moderate": "moderado",
        "heavy": "forte",
    },
}


@dataclass(frozen=True)
class Condition:
    """One WMO code in one language, or the honest unknown result."""

    code: int | None
    known: bool
    key: str
    text: str
    intensity: str | None
    intensity_text: str | None

    def as_dict(self) -> dict[str, int | str | None]:
        return {
            "weather_code": self.code,
            "weather": self.key,
            "weather_text": self.text,
            "intensity": self.intensity,
            "intensity_text": self.intensity_text,
        }


def canonical_language(value: str | None) -> str:
    """Map a locale name to one of ``LANGUAGES``, or ``en`` when unknown.

    Follows the same rules as the rest of Vilna (ADR 0009): ``uk_UA.UTF-8``
    becomes ``uk``, and ``ca_ES.UTF-8@valencia`` becomes ``ca@valencia``.
    """
    if not value or not str(value).strip():
        return "en"
    first = str(value).strip().replace("-", "_").lower()
    if first[:2] == "ca" and "valencia" in first:
        return "ca@valencia"
    lang = first.split(".")[0] if "@" in first else first.split(".")[0].split("_")[0]
    return lang if lang in LANGUAGES else "en"


def _as_code(value: object) -> int | None:
    """Return an int weather code, or None when ``value`` is not a code."""
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, float):
        if math.isfinite(value) and value.is_integer():
            return int(value)
        return None
    if isinstance(value, str):
        text = value.strip()
        if text.startswith("+"):
            text = text[1:]
        if text.startswith("-") and text[1:].isdigit():
            return int(text)
        if text.isdigit():
            return int(text)
    return None


def _phrase(key: str, lang: str) -> str:
    table = _TEXT[lang]
    return table[key]


def describe(code: object, lang: str | None = "en") -> Condition:
    """Describe ``code`` in ``lang`` (default English).

    An unknown or unreadable code returns the key ``unknown`` and never a
    guessed kind of weather. The raw integer is kept in ``code`` when the
    caller passed one; otherwise ``code`` is None.
    """
    language = canonical_language(lang)
    number = _as_code(code)
    if number is None or number not in _CODES:
        return Condition(
            code=number,
            known=False,
            key=UNKNOWN,
            text=_phrase(UNKNOWN, language),
            intensity=None,
            intensity_text=None,
        )
    key, intensity = _CODES[number]
    return Condition(
        code=number,
        known=True,
        key=key,
        text=_phrase(key, language),
        intensity=intensity,
        intensity_text=None if intensity is None else _phrase(intensity, language),
    )


def description(code: object, lang: str | None = "en") -> str:
    """The short phrase in ``lang``; ``unknown`` when the code is not known."""
    return describe(code, lang).text


def key(code: object) -> str:
    """The English gettext key, or ``unknown``."""
    return describe(code, "en").key


def intensity(code: object) -> str | None:
    """``light``, ``moderate`` or ``heavy`` when the code carries it."""
    return describe(code, "en").intensity


def texts(code: object) -> dict[str, str]:
    """The phrase in every language of ``LANGUAGES``."""
    return {lang: description(code, lang) for lang in LANGUAGES}


def message_ids() -> tuple[str, ...]:
    """Unique English gettext keys, including ``unknown`` and intensities."""
    keys = [entry[0] for entry in _CODES.values()]
    keys.extend([UNKNOWN, *INTENSITIES])
    # dict keeps the first occurrence, so intensities are not duplicated.
    return tuple(dict.fromkeys(keys))
