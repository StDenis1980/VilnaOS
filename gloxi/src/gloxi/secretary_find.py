# SPDX-License-Identifier: GPL-3.0-or-later
"""«Знайди програму для…»: words and fixed sentences of the recipe that finds apps.

Gloxi asks the programs tool (``org.vilna.mcp.apps``, ``search``) and says what it found
in fixed sentences; the model is not asked, so an app that is in no catalogue is never
made up. What the person wants the app for is read by the tool itself
(``vilna_mcp_apps.purposes``). Stems are folded when the module is imported.
"""

from __future__ import annotations

import re

from gloxi.tools import _fold


def _folded(stems: str) -> tuple[str, ...]:
    return tuple(_fold(stem) for stem in stems.split())


def _phrases(phrases: str) -> frozenset[str]:
    return frozenset(_fold(word) for word in phrases.split())


# "find", "recommend", "I need": the start of a request for an app.
ASK = _folded("""
    знайди знаити пошук пошукаи шукаи шукаю порадь порад підкажи запропонуи потрібн потрібен треба
    порекомендуи хочу$
    find search recommend suggest looking need$ know$ want$
    busca buscar encuentra recomienda recomiend sugiere necesito quiero$
    znajdź znaleźć szukaj szukam poleć polecisz potrzebuję potrzebuje chcę$
    finde finden suche suchen empfiehl empfehl brauche kennst möchte
    trouve trouver cherche chercher recommande conseille besoin veux$
    trova trovare cerca cercare consiglia consiglie serve$ bisogno voglio$
    găsește caută cauta recomandă recomanda sugerează nevoie vreau$
    najdi najít hledám hledej doporuč potřebuju potřebuji chci$
    rask ieškok ieskok ieškau rekomenduok patark reikia noriu$
    troba trobar busco recomana necessito vull$
    atopa recomenda necesito quero$
    bilatu aurkitu gomendatu behar nahi$
    procura procurar pesquisa encontra recomenda preciso quero$
""")
# "which", "what", "is there": also the start of a question about the computer ("which
# app is using the memory?"), so on its own it asks for nothing: a purpose must follow.
QUESTION = _folded("""
    яка$ який$ які$ яку$ яке$ чи$ якась$ якиись$ якісь$ which$ what$ qué$ cuál$ jaki$ jaka$ jakie$
    welche gibt$ quel
    quelle quale jaký$ jaká$ kokia kokią quin$ qual$ cal$
""")
# What marks that purpose after the program word. A bare "to" does not: "which app is
# connected to the internet?"
PURPOSE = _folded("""
    для$ щоб$ вміє$ вміють$ for$ para$ pour$ pro$ dla$ zum$ zur$ für$ per$ pentru$ skirta$
    use$ використ usar$ używać benutzen utiliser usare folosi použít naudoti
""")
# A question about what is already here is not a search of the store.
ALREADY = _folded(
    "installed встановлен instalad zainstalowan installiert installees installat "
    "nainstalovan idiegt instalatut"
)
# The program itself; these words are not part of what it is for.
PROGRAM = _folded("""
    програм застосун застосуно додаток$ додатка$ додатки$
    app$ apps$ appka appki application program programa programas programu programy programą
    programų programos programm programme aplicac aplicaç aplicativo aplikac aplikaci
    aplikację aplikazio anwendung logiciel software$ applicazion programma applicacion
    aplicaci aplicatie aplicație aplicații aplicatii programėl
""")
# Words that say what kind of program: they ask for one, and stay in the query.
KIND = _folded("""
    редактор editor editeur éditeur плеєр player гру$ гра$ ігри game games juego juegos
    spiel jeu gioco joc hra$ hrę gra$ grę žaidim xogo joko jogo
    *programm *software *app$ *-клієнт$ *-client$
""")
# Kinds of program that are asked for without the word "program". These are also things
# one asks about ("find in the browser"), so the request must name them almost at once.
BARE = _folded("""
    браузер browser$ navegador przeglądark navigateur prohlizec narsykl nabigatzaile
""")
MANAGED = _folded("password пароль паролів hasel passwort")
# "Find the browser history" asks for what is in it, not for a browser.
BARE_NOT_AFTER = _folded("history історі window вікн tab$ tabs$ вкладк bookmark закладк")
# "Яка програма відкриває pdf?": what is asked is a program that can.
OPENS = _folded("відкриває$ відкриє$ opens$ abre$ otwiera$ öffnet$ ouvre$ apre$ deschide$")
FOR = _phrases("для щоб for to para pour pro do dla zum zur für per pentru skirta per")
# Between the request and the program: the program word belongs to something else then
# ("find the letter about the program", "find in the program").
BLOCKERS = _phrases("""
    про в у із з на від about in on from with sobre en con desde von im bei mit
    dans sur avec nella nel su din despre
""")
# "Find the app settings", "знайди файл програми": the program word only says whose they are.
NOT_AFTER = _folded("""
    налаштуван settings ustawien einstellung ajustes réglages impostazioni setări nastaven
    nustatym файл file$ folder тека$ теку$
""")
FILE_OF = _folded("файл$ file$ fichier$ datei$ archivo$ fichero$ plik$ soubor$")
# A "program" that is no software, and a request to write one.
NOT_SOFTWARE = _folded("""
    конференц фестив концерт тренув тренуван дієт лояльн партнерськ телепрограм телеканал
    навчальн вступн передвибор
    conference festival concert workout training diet loyalty affiliate election curriculum
    konferenc festiwal trening conferencia conferència konferenz konferencij
    напиши написати створи створити
    write$ writing$ create develop escribe napisz schreibe écris scrivi scrie napiš parašyk
    escriu escribe idatzi escreve
    оновлен update aktualiz actualiz aggiorn atualiz atnaujin eguneratz
    зберіг зберегл завантажив завантажила учора вчора saved$ downloaded yesterday ayer wczoraj
    gestern hier$ ieri
    телевізор телевізору tv$ television televisión telewiz fernseh télé$ tonight
    нагада remind$ recuerda$ recuérdame przypomnij erinner rappelle ricordami primink
""")
# Words of the request that are not about what the app is for.
FILLERS = _phrases("""
    мені мене я якусь якии якии якась яку яка які чи є існує добру гарну хорошу безкоштовну
    просту будь ласка таку що можна
    me i my some any a an the is there good free best nice simple please can could you
    do use that which would
    un una unos alguna algún hay buena gratis mi por favor puedo
    jakiś jakąś jest dobry dobrą darmowy darmową mi proszę można
    ich mir mich ein eine einen gute gutes kostenlose bitte es kann du
    une des est ce il y a bon bonne gratuit gratuite moi stp
    uno c'è qualche buona gratuita per favore
    o vreo bun bună gratuit te rog există
    nějaký nějakou dobrý zdarma prosím je
    man kokią nors gerą nemokamą prašau yra
    alguna algun bona si us plau hi ha
    unha algunha boa hai
    bat bati mesedez on doako dago
    um uma algum alguma boa grátis há favor
    among серед
""")
# "Чим тут редагувати фото?": no word for a program, the verb asks for one.
WITH_WHAT = _folded("редагувати монтувати малювати сканувати")
# Only these may stand between "чим" and the verb: "чим небезпечно сканувати…" asks no app.
WITH_WHAT_BETWEEN = _phrases("тут мені можна краще")
WITH_WHAT_WORDS = 6
# "Чим обрізати відео?", "what can I use to trim a video?": no word for a program. All
# three are needed, so that "чим небезпечно сканувати…" is no search: one of these
# openings, a thing done with a program, and what it is done to.
OPENERS = tuple(
    tuple(_fold(w) for w in opener.split())
    for opener in [
        "чим",
        "якою програмою",
        "what can i use to",
        "what do i use to",
        "what should i use to",
        "what to use to",
        "with what",
        "con qué",
        "czym",
        "womit",
        "avec quoi",
        "con cosa",
        "con che",
        "cu ce",
        "čím",
        "kuo",
        "amb què",
        "con que",
        "com que",
        "com o que",
        "zerekin",
    ]
)
DOING = _folded("""
    обріза виріза склеї склеїт скороти вкороти відкри дивит слуха записа редагув монтув малюв
    сканув перетвор конверт стисн стискат читати
    cut$ trim$ crop$ merge$ join$ open$ view$ watch$ play$ record$ edit$ draw$ scan$ convert$
    compress$ read$
    recortar cortar unir abrir ver$ grabar editar dibujar escanear convertir comprimir leer$
    przyciąć przytnąć wyciąć skleić połączyć otworzyć oglądać słuchać nagrać edytować rysować
    zeskanować skanować przekonwertować skompresować czytać
    schneiden zuschneiden zusammenfügen öffnen ansehen anschauen hören aufnehmen bearbeiten
    zeichnen scannen umwandeln konvertieren komprimieren lesen$
    couper découper rogner fusionner ouvrir regarder écouter enregistrer monter modifier
    dessiner scanner numériser convertir compresser lire$
    tagliare ritagliare unire aprire guardare ascoltare registrare modificare montare disegnare
    scansionare convertire comprimere leggere$
    tăia decupa uni$ deschide viziona asculta înregistra edita desena scana converti comprima
    citi$
    ořezat oříznout sestřihat spojit otevřít přehrát poslouchat nahrát upravit kreslit
    naskenovat převést zkomprimovat číst$
    apkirpti iškirpti sujungti atidaryti žiūrėti klausyti įrašyti redaguoti piešti nuskaityti
    konvertuoti suspausti skaityti
    retallar tallar obrir veure escoltar enregistrar editar dibuixar escanejar convertir
    comprimir llegir
    recortar cortar abrir gravar desenhar digitalizar converter ler$
    moztu ebaki ireki ikusi entzun grabatu editatu marraztu eskaneatu bihurtu irakurri
""")
THING = _folded("""
    відео ролик фільм фото світлин зображен малюнк аудіо звук музик пісн екран pdf$ djvu$ epub$
    книжк qr$ документ
    video vidéo vídeo wideo vaizdo bideo$ bideoa movie film clip photo picture image foto imag
    zdjęci obraz bild imagen immagin imagine nuotrauk imatge imaxe argazki audio sound music
    musik música musica muzyk muzik muzică hudb muzik musique screen pantalla ekran bildschirm
    écran schermo ecra pantaila obrazovk document dokument documento
""")
# Words that may stand between the opening and the verb, beside the thing itself.
BETWEEN = _phrases("""
    тут мені можна краще зручно безкоштовно цьому
    a an the i can we you
    un una unos o um uma ein eine einen le la les il lo el los une bat
    puedo puedes se można mogę kann ich man puis je on peut posso si può pot putea můžu mohu lze
    galima galiu puc es pot podo pode dezaket daiteke ahal dut o
""")
WITH_WHAT_LIMIT = 9


def with_what(asked: str) -> str | None:
    """What "чим обрізати відео?" asks a program for, or None."""
    tokens = re.findall(r"\w+(?:['’·-]\w+)*", asked)
    folded = [_fold(t).replace("’", "'") for t in tokens]
    if not folded or len(folded) > WITH_WHAT_LIMIT or any(_is(w, NOT_SOFTWARE) for w in folded):
        return None
    if (
        3 < len(folded) <= 6
        and _is(folded[0], QUESTION)
        and _is(folded[1], PROGRAM)
        and _is(folded[2], OPENS)
        and any(_is(w, THING) for w in folded[3:])
    ):
        return " ".join(tokens[2:])[:MAX_QUERY]
    start = max((len(o) for o in OPENERS if tuple(folded[: len(o)]) == o), default=0)
    if not start:
        return None
    while start < len(folded) and folded[start] in BETWEEN:
        start += 1
    rest = folded[start:]
    verb = next((i for i, w in enumerate(rest) if _is(w, DOING)), None)
    if verb is None or not any(_is(w, THING) for w in rest):
        return None
    if not all(w in BETWEEN or _is(w, THING) for w in rest[:verb]):
        return None
    return " ".join(tokens[start:])[:MAX_QUERY]


# A second question after "є програма…?" is about that program, not a search.
MORE_ASKED = _phrases("чи як чому")
FIND_STEPS = 5  # words between the request and the program word, at most
MAX_WORDS = 25
MAX_QUERY = 120


def _is(word: str, stems: tuple[str, ...]) -> bool:
    for stem in stems:
        if stem.endswith("$"):
            if stem.startswith("*"):
                if word.endswith(stem[1:-1]) and word != stem[1:-1]:
                    return True
            elif word == stem[:-1]:
                return True
        elif stem.startswith("*"):
            if stem[1:] in word:
                return True
        elif word.startswith(stem):
            return True
    return False


def query(asked: str) -> str | None:
    """What to search the catalogue for, when the request asks for an app; "" when it asks
    for one without saying what for; None for any other message."""
    tokens = re.findall(r"\w+(?:['’·-]\w+)*", asked)
    folded = [_fold(t).replace("’", "'") for t in tokens]
    if not folded or len(folded) > MAX_WORDS or any(_is(w, NOT_SOFTWARE) for w in folded):
        return None
    programs = [
        i
        for i, w in enumerate(folded)
        if (_is(w, PROGRAM) or _is(w, KIND))
        and not (i and _is(folded[i - 1], FILE_OF))
        and not (i + 1 < len(folded) and _is(folded[i + 1], NOT_AFTER))
    ]
    asking = [i for i, w in enumerate(folded) if _is(w, ASK)]

    def named_at_once(at: int) -> bool:
        """An ask with at most one telling word between it and ``at``."""
        return any(
            i < at <= i + FIND_STEPS
            and not BLOCKERS.intersection(folded[i + 1 : at])
            and sum(w not in FILLERS for w in folded[i + 1 : at]) <= 1
            for i in asking
        )

    for i, w in enumerate(folded):
        after = folded[i + 1 : i + 2]
        managed = w == "manager" and i and _is(folded[i - 1], MANAGED)
        bare = _is(w, BARE) and not (after and _is(after[0], BARE_NOT_AFTER))
        if i not in programs and (managed or bare) and named_at_once(i):
            programs.append(i)
    programs.sort()
    if not programs:
        verb = next((i for i, w in enumerate(folded) if i and _is(w, WITH_WHAT)), 0)
        if (
            folded[0] == _fold("чим")
            and verb
            and WITH_WHAT_BETWEEN.issuperset(folded[1:verb])
            and len(folded) <= WITH_WHAT_WORDS
        ):
            return " ".join(tokens[verb:])[:MAX_QUERY]
        return None
    asks = [i for i, w in enumerate(folded) if _is(w, ASK) and i not in programs]
    questions = [i for i, w in enumerate(folded) if _is(w, QUESTION) and i not in programs]

    def leads_to(words: list[int], at: int) -> bool:
        return any(
            i < at <= i + FIND_STEPS and not BLOCKERS.intersection(folded[i + 1 : at])
            for i in words
        )

    def purpose_after(at: int) -> bool:
        for j in range(at + 1, min(at + 1 + FIND_STEPS, len(folded))):
            if folded[j] == "do":  # Polish "for", only there: "which apps do I have?"
                if j == at + 1 and folded[j + 1 : j + 2] not in (["i"], ["you"], ["we"]):
                    return True
            elif _is(folded[j], PURPOSE):
                return True
        return False

    def asked_for(at: int) -> bool:
        if leads_to(asks, at) or (leads_to(questions, at) and purpose_after(at)):
            return True
        # Basque and German put the verb last: "… programa bat bilatu".
        return any(at < i <= at + 3 and i == len(folded) - 1 for i in asks)

    # "Програма для монтажу відео": the program and its purpose, nothing else.
    opening = programs[0] == 0 and len(folded) > 2 and folded[1] in FOR
    # "Є програма для читання книжок?": only as the first word, "у мене є…" is no search.
    there_is = (
        folded[0] == "є" and purpose_after(programs[0]) and not MORE_ASKED.intersection(folded)
    )
    if not (opening or there_is or any(asked_for(i) for i in programs)):
        return None
    kept = [
        token
        for i, (token, word) in enumerate(zip(tokens, folded, strict=True))
        if not (i in asks or i in questions or word in FILLERS or _is(word, PROGRAM))
        and not (there_is and i == 0)
    ]
    while kept and _fold(kept[0]) in FOR:
        kept.pop(0)
    return " ".join(kept)[:MAX_QUERY]


def _say(
    head: str,
    pick: str,
    installed: str,
    how: str,
    none: str,
    need: str,
    failed: str,
    close: str,
) -> dict[str, str]:
    return {
        "find_head": head,
        "find_pick": pick,
        "find_installed": installed,
        "find_how": how,
        "find_none": none,
        "find_need": need,
        "find_failed": failed,
        "find_close": close,
    }


SAY: dict[str, dict[str, str]] = {
    "uk": _say(
        "Ось що є в Крамниці:",
        "рекомендує Вільна",
        "уже встановлено",
        "Щоб встановити, напиши: «Встанови {name}».",
        "У каталозі нічого не знайшлося для «{query}». Назви це інакше або переглянь розділи "
        "Крамниці.",
        "Для чого потрібна програма?",
        "Пошук у каталозі не вдався.",
        "Є лише схожі за словами; можливо, вони цього не вміють:",
    ),
    "en": _say(
        "Here is what the store has:",
        "recommended by Vilna",
        "already installed",
        "To install one, write: “Install {name}”.",
        "Nothing in the catalogue for “{query}”. Say it another way, or browse the sections "
        "of the store.",
        "What do you need the app for?",
        "The catalogue could not be searched.",
        "These only share some words with it and may not do it:",
    ),
    "es": _say(
        "Esto hay en la tienda:",
        "recomendado por Vilna",
        "ya instalado",
        "Para instalarlo, escribe: «Instala {name}».",
        "No hay nada en el catálogo para «{query}». Dilo de otra forma o mira las secciones "
        "de la tienda.",
        "¿Para qué necesitas el programa?",
        "No se pudo buscar en el catálogo.",
        "Estos solo coinciden en algunas palabras y quizá no lo hagan:",
    ),
    "pl": _say(
        "Oto co jest w sklepie:",
        "poleca Vilna",
        "już zainstalowany",
        "Aby zainstalować, napisz: „Zainstaluj {name}”.",
        "W katalogu nic nie ma dla „{query}”. Nazwij to inaczej albo przejrzyj działy sklepu.",
        "Do czego ma być ten program?",
        "Nie udało się przeszukać katalogu.",
        "Te pasują tylko niektórymi słowami i mogą tego nie potrafić:",
    ),
    "de": _say(
        "Das gibt es im Laden:",
        "von Vilna empfohlen",
        "schon installiert",
        "Zum Installieren schreibe: „Installiere {name}“.",
        "Im Katalog gibt es nichts zu „{query}“. Sag es anders oder sieh dir die Bereiche des "
        "Ladens an.",
        "Wofür brauchst du das Programm?",
        "Der Katalog konnte nicht durchsucht werden.",
        "Diese passen nur in einzelnen Wörtern und können es vielleicht nicht:",
    ),
    "fr": _say(
        "Voici ce que propose la boutique :",
        "recommandé par Vilna",
        "déjà installé",
        "Pour l’installer, écris : « Installe {name} ».",
        "Rien dans le catalogue pour « {query} ». Dis-le autrement ou parcours les rubriques "
        "de la boutique.",
        "Pour quoi as-tu besoin du programme ?",
        "La recherche dans le catalogue a échoué.",
        "Ceux-ci ne partagent que quelques mots et ne le font peut-être pas :",
    ),
    "it": _say(
        "Ecco cosa c’è nella bottega:",
        "consigliato da Vilna",
        "già installato",
        "Per installarlo scrivi: «Installa {name}».",
        "Nel catalogo non c’è nulla per «{query}». Dillo in un altro modo o sfoglia le sezioni "
        "della bottega.",
        "A cosa ti serve il programma?",
        "Non è stato possibile cercare nel catalogo.",
        "Questi hanno solo alcune parole in comune e forse non lo fanno:",
    ),
    "ro": _say(
        "Iată ce există în prăvălie:",
        "recomandat de Vilna",
        "deja instalat",
        "Ca să instalezi, scrie: „Instalează {name}”.",
        "Nu există nimic în catalog pentru „{query}”. Spune altfel sau răsfoiește secțiunile.",
        "La ce îți trebuie programul?",
        "Nu am putut căuta în catalog.",
        "Acestea se potrivesc doar prin câteva cuvinte și poate nu fac asta:",
    ),
    "cs": _say(
        "Tohle najdeš v krámku:",
        "doporučuje Vilna",
        "už nainstalováno",
        "Pro instalaci napiš: „Nainstaluj {name}“.",
        "V katalogu nic pro „{query}“ není. Řekni to jinak nebo projdi oddíly krámku.",
        "K čemu program potřebuješ?",
        "Katalog se nepodařilo prohledat.",
        "Tyhle se shodují jen v některých slovech a možná to neumí:",
    ),
    "lt": _say(
        "Štai kas yra krautuvėlėje:",
        "rekomenduoja Vilna",
        "jau įdiegta",
        "Norėdami įdiegti, parašykite: „Įdiek {name}“.",
        "Kataloge nieko nėra pagal „{query}“. Pasakykite kitaip arba peržiūrėkite skyrius.",
        "Kam reikia programos?",
        "Nepavyko ieškoti kataloge.",
        "Šios sutampa tik keliais žodžiais ir galbūt to nemoka:",
    ),
    "ca": _say(
        "Això és el que hi ha a la botiga:",
        "recomanat per Vilna",
        "ja instal·lat",
        "Per instal·lar-lo, escriu: «Instal·la {name}».",
        "Al catàleg no hi ha res per a «{query}». Digues-ho d’una altra manera o mira les "
        "seccions de la botiga.",
        "Per a què necessites el programa?",
        "No s’ha pogut cercar al catàleg.",
        "Aquests només coincideixen en algunes paraules i potser no ho fan:",
    ),
    "gl": _say(
        "Isto é o que hai na tenda:",
        "recomendado por Vilna",
        "xa instalado",
        "Para instalalo, escribe: «Instala {name}».",
        "No catálogo non hai nada para «{query}». Dío doutro xeito ou mira as seccións da tenda.",
        "Para que precisas o programa?",
        "Non se puido buscar no catálogo.",
        "Estes só coinciden nalgunhas palabras e quizais non o fagan:",
    ),
    "eu": _say(
        "Hau dago dendan:",
        "Vilnak gomendatua",
        "instalatuta dago",
        "Instalatzeko, idatzi: «Instalatu {name}».",
        "Katalogoan ez dago ezer «{query}» bilaketarako. Esan beste modu batera edo begiratu "
        "dendako atalak.",
        "Zertarako behar duzu programa?",
        "Ezin izan da katalogoan bilatu.",
        "Hauek hitz batzuk baino ez dituzte bat, eta agian ez dira horretarako gai:",
    ),
    "pt": _say(
        "Isto é o que há na loja:",
        "recomendado pela Vilna",
        "já instalado",
        "Para instalar, escreve: «Instala {name}».",
        "Não há nada no catálogo para «{query}». Diz de outra forma ou vê as secções da loja.",
        "Para que precisas do programa?",
        "Não foi possível pesquisar o catálogo.",
        "Estes só coincidem em algumas palavras e talvez não o façam:",
    ),
}
SAY["ca@valencia"] = {**SAY["ca"], "find_none": SAY["ca"]["find_none"].replace("Digues", "Dis")}
WHY = {
    "uk": "Пошукати програму в Крамниці",
    "en": "Look for an app in the store",
    "es": "Buscar un programa en la tienda",
}
