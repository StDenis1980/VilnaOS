# SPDX-License-Identifier: GPL-3.0-or-later
"""Fixed words of the web search: the question before personal data (D141), and no key.

``mcp/websearch`` holds such a query back and returns the exact text it would
send, with identifiers already masked. Gloxi shows it in fixed words; only a
plain "yes" sends it (``net_consent.reply``). No model reads the answer.
"""

from __future__ import annotations

from gloxi import net_consent

QUESTION = {
    "uk": "У пошуковому запиті є особисті дані. Ось що буде надіслано:\n\n«{q}»\n\nНадіслати?",
    "en": "The search query has personal data. This is what will be sent:\n\n“{q}”\n\nSend it?",
    "es": "La búsqueda contiene datos personales. Esto es lo que se enviará:\n\n«{q}»\n\n¿Enviar?",
    "pl": "Zapytanie zawiera dane osobowe. Zostanie wysłane:\n\n„{q}”\n\nWysłać?",
    "de": "Die Suchanfrage enthält persönliche Daten. Gesendet wird:\n\n„{q}“\n\nSenden?",
    "fr": "La recherche contient des données personnelles. Sera envoyé :\n\n« {q} »\n\nEnvoyer ?",
    "it": "La ricerca contiene dati personali. Ecco cosa verrà inviato:\n\n«{q}»\n\nInviare?",
    "ro": "Căutarea conține date personale. Iată ce va fi trimis:\n\n„{q}”\n\nTrimit?",
    "cs": "Dotaz obsahuje osobní údaje. Odešle se:\n\n„{q}“\n\nOdeslat?",
    "lt": "Paieškos užklausoje yra asmens duomenų. Bus išsiųsta:\n\n„{q}“\n\nSiųsti?",
    "ca": "La cerca conté dades personals. Això és el que s'enviarà:\n\n«{q}»\n\nL'envio?",
    "gl": "A busca contén datos persoais. Isto é o que se enviará:\n\n«{q}»\n\nEnvíoa?",
    "eu": "Bilaketak datu pertsonalak ditu. Hau bidaliko da:\n\n«{q}»\n\nBidali?",
    "pt": "A pesquisa contém dados pessoais. Isto é o que será enviado:\n\n«{q}»\n\nEnviar?",
}


def question(query: str, lang: str | None) -> str:
    base = (lang or "en").split("@")[0].split("_")[0].split("-")[0]
    base = base if base in QUESTION else "en"
    return f"{QUESTION[base].format(q=query)} {net_consent.HINT[base]}"


NO_KEY = {
    "uk": "Вебпошук не налаштовано: потрібен ваш ключ Brave Search API.",
    "en": "Web search is not set up: it needs your Brave Search API key.",
    "es": "La búsqueda web no está configurada: necesita tu clave de Brave Search API.",
    "pl": "Wyszukiwanie nie jest skonfigurowane: potrzebny jest Twój klucz Brave Search API.",
    "de": "Die Websuche ist nicht eingerichtet: Dafür braucht es Ihren Brave-Search-API-Schlüssel.",
    "fr": "La recherche web n'est pas configurée : il faut votre clé Brave Search API.",
    "it": "La ricerca web non è configurata: serve la tua chiave Brave Search API.",
    "ro": "Căutarea web nu este configurată: e nevoie de cheia dvs. Brave Search API.",
    "cs": "Vyhledávání není nastavené: je potřeba váš klíč Brave Search API.",
    "lt": "Paieška nesukonfigūruota: reikia jūsų Brave Search API rakto.",
    "ca": "La cerca web no està configurada: cal la teva clau de Brave Search API.",
    "gl": "A busca web non está configurada: precisa a túa clave de Brave Search API.",
    "eu": "Web-bilaketa ez dago konfiguratuta: zure Brave Search API gakoa behar da.",
    "pt": "A pesquisa na web não está configurada: precisa da sua chave Brave Search API.",
}


def no_key(lang: str | None) -> str:
    base = (lang or "en").split("@")[0].split("_")[0].split("-")[0]
    return NO_KEY.get(base, NO_KEY["en"])
