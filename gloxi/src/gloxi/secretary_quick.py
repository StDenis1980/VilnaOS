# SPDX-License-Identifier: GPL-3.0-or-later
"""Words and fixed sentences of the small desktop recipes of ``gloxi.secretary``.

The list of installed programs and "open the first one", the volume ("quieter", "louder",
"set it to 30") and the open windows ("read the first one", "press the first button").
Like the other recipes, Gloxi makes the calls itself and says the result in fixed sentences;
the model is not asked at all. Stems are folded when the module is imported.
"""

from __future__ import annotations

from gloxi import secretary_settings, secretary_toggles
from gloxi.tools import _fold


def _folded(stems: tuple[str, ...]) -> tuple[str, ...]:
    return tuple(_fold(stem) for stem in stems)


VOLUME = _folded((
    "гучн", "volume", "volumen", "volum", "głośn", "lautstärke", "hlasitost", "garsum",
    "bolum", "sound", "звук",
))  # fmt: skip
# "Mute" is another request (set_mute): these words keep it away from the volume.
MUTE = _folded((
    "mute", "muted", "мют", "вимкн", "вимик", "silenc", "mudo", "muet", "stumm",
    "wycisz", "mut$", "muto", "tildy", "nutil",
))  # fmt: skip
QUIETER = _folded((
    "тихіш", "зменш", "знизь", "нижч", "quiet", "lower", "softer", "down$", "reduc", "decreas",
    "baj", "cisz", "zmniejsz", "obniż", "leiser", "senk", "runter", "baiss", "dimin", "moins",
    "abbass", "scad", "incet", "scaz", "micsor", "tiše", "tise", "ztiš", "sniz", "tyliau",
    "sumaž", "baix", "abaix", "redu", "baxu", "jaits", "gutxi", "diminu", "menos",
))  # fmt: skip
LOUDER = _folded((
    "гучніш", "голосніш", "збільш", "підвищ", "louder", "raise", "higher", "up$", "increas",
    "alto", "alz", "sub", "aument", "głośnie", "zwiększ", "podgłośn", "lauter", "erhöh", "mehr",
    "plus", "augment", "monte", "hauss", "alza", "sali", "tare$", "creste", "maresc",
    "hlasitej", "zesil", "zvys", "garsiau", "padidin", "didin", "alt$", "puja", "augm",
    "sobe", "altuago", "igo", "handit",
))  # fmt: skip
APPS_WORD = _folded((
    "програм", "застос", "app", "apps", "aplicac", "aplikac", "program", "anwendung", "applicat",
    "applicazion", "aplica", "aplik", "programa", "aplikazio",
))  # fmt: skip
OPEN_WORD = _folded((
    "відкри", "запуст", "open", "launch", "start", "abre", "abr$", "lanza", "otwórz", "otworz",
    "uruchom", "öffne", "offne", "starte", "ouvre", "lance", "apri", "avvia", "deschide",
    "porneste", "otevři", "otevri", "spust", "atidar", "paleisk", "obre", "ireki", "inici",
    "abra", "execut",
))  # fmt: skip
LISTING = _folded((
    "які", "яки", "покаж", "перелік", "список", "встановл", "what", "which", "show", "list",
    "installed", "qué", "que$", "cual", "muestr", "instalad", "jakie", "jakich", "pokaż",
    "pokaz", "wyświetl", "zainstal", "welche", "zeig", "installiert", "quelles", "montre",
    "affiche", "install", "quali", "mostra", "care", "arata", "instalat", "jaké", "jake",
    "ukaž", "ukaz", "nainstal", "kokie", "parod", "įdiegt", "idiegt", "quins", "mostr", "cales",
    "zein", "erakutsi", "quais", "mostre", "liste",
))  # fmt: skip
WINDOW_WORD = _folded((
    "вікн", "window", "ventana", "okn", "fenster", "fenêtre", "fenetre", "finestr", "fereastr",
    "lang", "ventan", "leiho", "janela",
))  # fmt: skip
READ_WORD = _folded((
    "прочита", "read", "lee$", "leer", "przeczyta", "lies", "lesen", "lis$", "lire", "leggi",
    "citeste", "přečti", "precti", "perskaity", "llegeix", "le$", "irakur", "leia",
))  # fmt: skip
PRESS_WORD = _folded((
    "натисн", "press", "puls", "nacisn", "drück", "druck", "appuie", "premi", "apasa", "stiskn",
    "stisk", "paspausk", "prem$", "preme", "sakatu", "pressione", "click", "клац",
))  # fmt: skip
BUTTON_WORD = _folded((
    "кнопк", "button", "botón", "boton", "przycisk", "knopf", "schaltfl", "bouton", "pulsante",
    "buton", "tlačítk", "tlacitk", "mygtuk", "botó", "botoi", "botão", "botao",
))  # fmt: skip
INDEX = (
    (0, _folded((
        "перш", "first", "primer", "pierwsz", "erste", "premier", "primo", "prima", "primul",
        "prvn", "pirm", "lehen", "primeir",
    ))),
    (1, _folded((
        "друг", "second", "segund", "drug", "zweite", "deuxi", "secondo", "doilea", "druh",
        "antr", "segon", "bigarren",
    ))),
    (2, _folded((
        "трет", "third", "tercer", "trzec", "dritte", "troisi", "terzo", "treilea", "tret",
        "trec", "tređ", "trecia", "hirugarren", "terceir",
    ))),
    (-1, _folded((
        "остан", "last$", "ultim", "ostatn", "letzte", "dernier", "ultimo", "posledn", "paskutin",
        "azken",
    ))),
)  # fmt: skip

_KEYS = (
    "apps_head", "apps_none", "app_opened", "volume_now", "volume_set", "windows_head",
    "windows_none", "window_read", "window_empty", "pressed", "need_pick", "quick_failed",
)  # fmt: skip

_TEXTS: dict[str, tuple[str, ...]] = {
    "uk": (
        "Встановлені програми:",
        "Встановлених програм не знайшов.",
        "Я відкрив програму {name}, як ти просив.",
        "Гучність зараз {percent}%.",
        "Гучність тепер {percent}%.",
        "Відкриті вікна:",
        "Відкритих вікон не бачу.",
        "У вікні «{title}» бачу:",
        "У цьому вікні нема що натиснути.",
        "Натиснув «{name}».",
        "Скажи, яку саме: першу, другу чи останню.",
        "Не вдалося це зробити.",
    ),
    "en": (
        "These are the programs installed on your computer:",
        "I found no installed programs.",
        "I opened {name} for you, as you asked.",
        "The volume is {percent}%.",
        "The volume is now {percent}%.",
        "These are the windows that are open on your screen:",
        "I see no open windows.",
        "In the window “{title}” I see:",
        "There is nothing to press in this window.",
        "I pressed the button “{name}” for you, as you asked.",
        "Say which one: the first, the second or the last.",
        "I could not do that.",
    ),
    "es": (
        "Estos son los programas que tienes instalados en el equipo:",
        "No encontré programas instalados.",
        "He abierto {name} para ti, como me pediste.",
        "El volumen es {percent}%.",
        "El volumen ahora es {percent}%.",
        "Estas son las ventanas que están abiertas en tu pantalla:",
        "No veo ventanas abiertas.",
        "En la ventana «{title}» veo:",
        "No hay nada que pulsar en esta ventana.",
        "He pulsado el botón «{name}» por ti, como me pediste.",
        "Dime cuál: la primera, la segunda o la última.",
        "No pude hacerlo.",
    ),
    "pl": (
        "Oto programy, które masz zainstalowane na komputerze:",
        "Nie znalazłem zainstalowanych programów.",
        "Otworzyłem: {name}.",
        "Głośność wynosi {percent}%.",
        "Głośność wynosi teraz {percent}%.",
        "Oto okna, które są teraz otwarte na ekranie:",
        "Nie widzę otwartych okien.",
        "W oknie „{title}” widzę:",
        "W tym oknie nie ma nic do naciśnięcia.",
        "Nacisnąłem „{name}”.",
        "Powiedz który: pierwszy, drugi czy ostatni.",
        "Nie udało się tego zrobić.",
    ),
    "de": (
        "Das sind die Programme, die auf deinem Computer installiert sind:",
        "Ich habe keine installierten Programme gefunden.",
        "{name} geöffnet.",
        "Die Lautstärke ist {percent}%.",
        "Die Lautstärke ist jetzt {percent}%.",
        "Das sind die Fenster, die auf deinem Bildschirm offen sind:",
        "Ich sehe keine offenen Fenster.",
        "Im Fenster „{title}“ sehe ich:",
        "In diesem Fenster gibt es nichts zu drücken.",
        "„{name}“ gedrückt.",
        "Sag welches: das erste, das zweite oder das letzte.",
        "Das konnte ich nicht tun.",
    ),
    "fr": (
        "Voici les programmes qui sont installés sur ton ordinateur :",
        "Je n'ai trouvé aucun programme installé.",
        "J'ai ouvert {name} pour toi, comme tu l'as demandé.",
        "Le volume est à {percent} %.",
        "Le volume est maintenant à {percent} %.",
        "Voici les fenêtres qui sont ouvertes sur ton écran :",
        "Je ne vois aucune fenêtre ouverte.",
        "Dans la fenêtre « {title} », je vois :",
        "Il n'y a rien à presser dans cette fenêtre.",
        "J'ai appuyé sur le bouton « {name} » pour toi, comme tu l'as demandé.",
        "Dis lequel : le premier, le deuxième ou le dernier.",
        "Je n'ai pas pu le faire.",
    ),
    "it": (
        "Questi sono i programmi che hai installato sul computer:",
        "Non ho trovato programmi installati.",
        "Ho aperto {name}.",
        "Il volume è {percent}%.",
        "Il volume ora è {percent}%.",
        "Queste sono le finestre che sono aperte sul tuo schermo:",
        "Non vedo finestre aperte.",
        "Nella finestra «{title}» vedo:",
        "Non c'è nulla da premere in questa finestra.",
        "Ho premuto «{name}».",
        "Dimmi quale: il primo, il secondo o l'ultimo.",
        "Non sono riuscito a farlo.",
    ),
    "ro": (
        "Acestea sunt programele pe care le ai instalate pe calculator:",
        "Nu am găsit programe instalate.",
        "Am deschis {name} pentru tine, cum ai cerut.",
        "Volumul este {percent}%.",
        "Volumul este acum {percent}%.",
        "Acestea sunt ferestrele care sunt deschise pe ecranul tău:",
        "Nu văd ferestre deschise.",
        "În fereastra „{title}” văd:",
        "Nu este nimic de apăsat în această fereastră.",
        "Am apăsat butonul „{name}” pentru tine, cum ai cerut.",
        "Spune care: prima, a doua sau ultima.",
        "Nu am putut face asta.",
    ),
    "cs": (
        "Nainstalované programy:",
        "Nenašel jsem žádné nainstalované programy.",
        "Otevřel jsem {name}.",
        "Hlasitost je nastavena na {percent} %.",
        "Hlasitost je teď nastavena na {percent} %.",
        "Otevřená okna:",
        "Nevidím žádná otevřená okna.",
        "V okně „{title}“ vidím:",
        "V tomto okně není co stisknout.",
        "Stisknul jsem „{name}“.",
        "Řekni které: první, druhé nebo poslední.",
        "To se mi nepodařilo.",
    ),
    "lt": (
        "Įdiegtos programos:",
        "Įdiegtų programų nerasta.",
        "Atidariau programą {name}, kaip prašei.",
        "Garsumas yra {percent} %.",
        "Garsumas dabar yra {percent} %.",
        "Štai langai, kurie dabar atidaryti tavo ekrane:",
        "Atidarytų langų nematau.",
        "Lange „{title}“ matau:",
        "Šiame lange nėra ką spausti.",
        "Paspaudžiau mygtuką „{name}“, kaip prašei.",
        "Pasakyk kurią: pirmą, antrą ar paskutinę.",
        "Nepavyko to padaryti.",
    ),
    "ca": (
        "Programes instal·lats:",
        "No he trobat programes instal·lats.",
        "He obert {name}.",
        "El volum és {percent}%.",
        "El volum ara és {percent}%.",
        "Aquestes són les finestres que són obertes a la teva pantalla:",
        "No veig finestres obertes.",
        "A la finestra «{title}» veig:",
        "En aquesta finestra no hi ha res per prémer.",
        "He premut «{name}».",
        "Digues quina: la primera, la segona o l'última.",
        "No ho he pogut fer.",
    ),
    "gl": (
        "Estes son os programas que tes instalados no ordenador:",
        "Non atopei programas instalados.",
        "Abrín o programa {name} para ti, como che pedín.",
        "O volume é {percent}%.",
        "O volume agora é {percent}%.",
        "Estas son as xanelas que están abertas na túa pantalla:",
        "Non vexo xanelas abertas.",
        "Na xanela «{title}» vexo:",
        "Nesta xanela non hai nada que premer.",
        "Premín o botón «{name}» por ti, como pediches.",
        "Dime cal: a primeira, a segunda ou a última.",
        "Non o puiden facer.",
    ),
    "eu": (
        "Hauek dira zure ordenagailuan instalatuta dauzkazun programak:",
        "Ez dut instalatutako programarik aurkitu.",
        "{name} ireki dut.",
        "Orain bolumena %{percent} da, zuk eskatu bezala.",
        "Bolumena orain %{percent} da.",
        "Hauek dira zure pantailan irekita dauden leihoak:",
        "Ez dut leiho irekirik ikusten.",
        "«{title}» leihoan hau ikusten dut:",
        "Leiho honetan ez dago sakatzeko ezer.",
        "«{name}» sakatu dut.",
        "Esan zein: lehena, bigarrena edo azkena.",
        "Ezin izan dut egin.",
    ),
    "pt": (
        "Estes são os programas que você tem instalados no computador:",
        "Não encontrei programas instalados.",
        "Abri {name} para você, como pediu.",
        "O volume é {percent}%.",
        "O volume agora é {percent}%.",
        "Estas são as janelas que estão abertas no seu ecrã:",
        "Não vejo janelas abertas.",
        "Na janela «{title}» vejo:",
        "Não há nada para pressionar nesta janela.",
        "Pressionei o botão «{name}» por você, como pediu.",
        "Diga qual: a primeira, a segunda ou a última.",
        "Não consegui fazer isso.",
    ),
}

SAY: dict[str, dict[str, str]] = {
    lang: dict(zip(_KEYS, row, strict=True)) for lang, row in _TEXTS.items()
}
SAY["ca@valencia"] = SAY["ca"]


# Whole words of the requests above, by language, to tell the language of a short message
# ("tyliau", "otwórz pierwszy") that the general guess has nothing to go by for.
_HINT_WORDS = {
    "uk": "яка гучність гучніше тихіше які програми встановлені вікна відкриті відкрий першу "
    "другу останню прочитай перше натисни кнопку ще",
    "en": "what whats volume louder quieter lower installed programs apps windows open first "
    "second last read press button even turn up down",
    "es": "cuál volumen más bajo alto aún programas instalados ventanas abiertas abre primera "
    "primero segunda última lee pulsa botón qué",
    "pl": "jaka głośność głośniej ciszej jeszcze jakie programy zainstalowane okna otwarte otwórz "
    "pierwszy pierwszą drugi ostatni przeczytaj naciśnij przycisk",
    "de": "wie laut lautstärke lauter leiser noch welche programme installiert fenster offen "
    "öffne erste ersten letzte lies drücke taste knopf",
    "fr": "quel volume plus fort moins encore quels programmes installés fenêtres ouvertes ouvre "
    "premier première dernier lis appuie bouton",
    "it": "qual volume più alto basso ancora quali programmi installati finestre aperte apri primo "
    "prima ultimo leggi premi pulsante",
    "ro": "care volumul mai tare încet ce programe instalate ferestre deschise deschide prima "
    "primul ultima citește apasă butonul",
    "cs": "jaká hlasitost hlasitěji tišeji ještě jaké programy nainstalované okna otevřená otevři "
    "první poslední přečti stiskni tlačítko",
    "lt": "koks garsumas garsiau tyliau dar kokios programos įdiegtos langai atidaryti atidaryk "
    "pirmą pirmas paskutinę perskaityk paspausk mygtuką",
    "ca": "quin volum més alt baix encara quins programes instal·lats finestres obertes obre "
    "primera primer última llegeix prem botó",
    "gl": "cal volume máis alto baixo aínda cales programas instalados xanelas abertas abre "
    "primeira primeiro última le preme botón",
    "eu": "zein bolumena altuago baxuago oraindik programak instalatuta leihoak irekiak ireki "
    "lehena azkena irakurri sakatu botoia",
    "pt": "qual volume mais alto baixo ainda quais programas instalados janelas abertas abre "
    "primeira primeiro última lê pressiona botão",
}
HINTS = {
    lang: frozenset(
        _fold(w)
        for w in " ".join(
            (words, secretary_settings.HINT_WORDS[lang], secretary_toggles.HINT_WORDS[lang])
        ).split()
    )
    for lang, words in _HINT_WORDS.items()
}


def hinted_language(text: str) -> str | None:
    """The language most of the words of a short request belong to; None when unsure."""
    import re

    words = set(re.findall(r"\w+", _fold(text)))
    scores = {lang: len(words & known) for lang, known in HINTS.items()}
    best = max(scores.values(), default=0)
    leaders = [lang for lang, score in scores.items() if score == best]
    if not best or len(leaders) != 1:
        return None
    # One-letter words only break ties: "a" alone made "Make a copy of Documents"
    # Galician (#1058).
    return leaders[0] if any(len(w) > 1 for w in words & HINTS[leaders[0]]) else None
