# SPDX-License-Identifier: Apache-2.0
"""What a person wants a program for, in the 15 languages of ADR 0009.

The catalogues describe apps mostly in English, so "програма для монтажу відео" matches
no word of them. A purpose here is two things: the words a person uses for it, and what
an app that serves it says about itself (its AppStream categories, or words of its
English name, summary and keywords). No model is involved, and nothing is looked up
outside the computer.

A stem matches the start of a word; ``*stem`` matches anywhere in it (German and
Lithuanian compounds), ``word$`` only the whole word. Words are compared lower case
and without accents.
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass

from vilna_mcp_apps.appstream import Component


def fold(text: str) -> str:
    decomposed = unicodedata.normalize("NFKD", text.casefold())
    return "".join(c for c in decomposed if not unicodedata.combining(c))


def words(text: str) -> list[str]:
    return re.findall(r"\w+", fold(text))


# Words of a request that say nothing about the app: "a free program for ...".
_STOP = """
a an the for to of and or with on in my me some any good free best simple app apps
application applications program programs tool software
програма програму програми програм застосунок застосунки додаток для щоб і та або з на в у
мені мій якусь якийсь добру гарну безкоштовну просту
un una el la los las para por de del y o con mi aplicacion aplicaciones programa programas
dla do i lub z na w aplikacja aplikacje aplikacji program programy programu
ein eine einen der die das fur zum zur und oder mit anwendung programm programme
une le les des pour et ou avec mon logiciel application
uno gli per e applicazione programma
pentru si sau cu aplicatie aplicatia aplicatii
pro a nebo s aplikace aplikaci
skirta ir arba su programa programele
amb per i aplicacio aplicacions
unha un para co aplicacion
bat eta edo aplikazio programa
um uma para com aplicacao
"""
STOP = frozenset(words(_STOP))


@dataclass(frozen=True)
class Purpose:
    name: str
    said: tuple[tuple[str, ...], ...]  # every group must be in the request
    categories: tuple[tuple[str, ...], ...] = ()  # any tuple, all of its categories
    text: str = ""  # or a regex over the English name, summary and keywords


def _p(name, *said, categories=(), text=""):
    groups = tuple(tuple(fold(s) for s in group.split()) for group in said)
    cats = tuple(tuple(c.casefold() for c in group.split("+")) for group in categories)
    return Purpose(name, groups, cats, text)


_VIDEO = (
    "відео ролик фільм movie vide filmy filmik film$ filmu filmów filme clip wideo vídeo bideo "
    "vaizdo"
)
_PHOTO = (
    "фото photo$ photos foto fotos fotografi zdjec zdjęć bild$ bilder imagen imagenes image "
    "images zobrazen obraz$ obrazk obrázk nuotrauk imatge imaxe argazki irudi imagem imagens "
    "знімк зображен світлин immagin imagine poze"
)
_EDIT = (
    "редаг монтаж монтув обробк оброб edit retouch retoc recort editar edicion edición "
    "montar montaje edycj edyt montaz montaż obróbk bearbeit *bearbeit *schnitt *schneid "
    "montage monter retouch modif montaggio editare uprav stříh strih redagav "
    "redag montaż editatu editor "
    # Cut, trim, join: "чим обрізати відео".
    "обріза виріза склеї склеїт скороти вкороти cut$ cuts$ cutting$ trim crop$ cropping$ merge$ "
    "join$ recort cortar przyci przytn wyci sklei skleja zusammenfüg *zuschneid couper$ découper "
    "rogner taglia ritaglia tăia$ taiat$ decupa ořez oříz sestřih apkirp iškirp karpy retall "
    "tallar moztu ebaki aparar"
)
_CONVERT = (
    "перетвор конверт стисн стискат convert compress convertir comprimir konwert skompres kompres "
    "umwandel konvertier komprimier convertire comprimi converti comprima převést prevest převod "
    "konvertuo suspaus suglaud bihurtu trinkotu converter"
)
_WATCH = (
    "дивит перегляд програвач плеєр відтвор watch play player ver$ reproduc odtwarz ogląd "
    "oglad abspiel anschau wiedergab regarder lire$ lecteur guardar riprodu vizion redare "
    "přehrá prehra sledova žiūrė ziure grotuv veure reproductor ikusi assistir tocar"
)
_AUDIO = (
    "аудіо звук музик пісн audio sound music musik música musica muzyk muzik muzică hudb "
    "muzik garso musique canzon piosen lied song cancion canción chanson soinu"
)
_RECORD = (
    "запис record grabar grabacion grabación nagryw nagrać aufnehm aufnahm enregistr registr "
    "înregistr inregistr nahráv nahrav įraš iras grava gravar grabar"
)
_SCREEN = "екран screen pantalla ekran bildschirm écran ecran schermo ecra pantaila tela$ obrazovk"
_DRAW = (
    "малюва малюнк draw paint sketch dibuj pintar rysow rysun zeichn *zeichn malen dessin "
    "disegn desen desena kresl piešim piesim dibuix debux marraz desenh ilustr illustr"
)

PURPOSES: tuple[Purpose, ...] = (
    _p(
        "video editing",
        _VIDEO,
        _EDIT,
        categories=("AudioVideoEditing+Video",),
        text=r"video (editor|editing)|edit(ing)? videos?",
    ),  # fmt: skip
    _p(
        "video playing",
        _VIDEO,
        _WATCH,
        categories=("Player+Video",),
        text=r"(video|media) player",
    ),  # fmt: skip
    _p(
        "video conversion",
        _VIDEO,
        _CONVERT,
        text=r"(video|media) (converter|transcoder|compressor)|(convert|compress)(ing)? "
        r"(your )?(videos?|video files|media files)|transcod",
    ),  # fmt: skip
    _p(
        "photo viewing",
        _PHOTO,
        _WATCH,
        categories=("Viewer+Graphics",),
        text=r"(image|photo|picture) (viewer|manager|organi[sz]er)",
    ),  # fmt: skip
    _p(
        "djvu",
        "djvu$ djv$",
        text=r"\bdjvu\b",
    ),  # fmt: skip
    _p(
        "photo editing",
        _PHOTO,
        _EDIT,
        categories=("RasterGraphics", "Photography+Graphics"),
        text=r"(photo|image) (editor|editing|processing)|edit(ing)? (photos|images)",
    ),  # fmt: skip
    _p(
        "drawing",
        _DRAW,
        categories=("2DGraphics+RasterGraphics", "VectorGraphics"),
        text=r"\b(drawing|painting|paint|sketch)\b",
    ),  # fmt: skip
    _p(
        "screen recording",
        _SCREEN,
        _RECORD,
        # OBS Studio says only "Live stream and record videos".
        text=r"screen ?(recorder|recording|cast)|record (your |the )?screen|"
        r"live stream(ing)? and record",
    ),  # fmt: skip
    _p(
        "audio editing",
        _AUDIO,
        _EDIT + " " + _RECORD,
        categories=("AudioVideoEditing+Audio", "Recorder+Audio"),
        text=r"(audio|sound) (editor|editing|recorder)",
    ),  # fmt: skip
    _p(
        "music playing",
        "музик пісн music musik música musica muzyk muzik muzică hudb musique canzon piosen",
        _WATCH + " слуха listen escuch słucha slucha hör hoer écout ecout ascolt asculta "
        "poslouch klausy escolt escoit entzun ouvir",
        categories=("Player+Audio", "Music+Player"),
        text=r"(music|audio) player|listen to music",
    ),  # fmt: skip
    _p(
        "sheet music",
        "партитур нотн ноти$ partitur spartit nuty$ noten$",
        text=r"sheet music|music (notation|scores?)|score (editor|writer)",
    ),  # fmt: skip
    _p(
        "sheet music",
        "sheet$",
        "music$",
        text=r"sheet music|music (notation|scores?)|score (editor|writer)",
    ),  # fmt: skip
    _p(
        "3d",
        "3d$ 3д тривимір tridimension",
        categories=("3DGraphics",),
        text=r"\b3d (model|modeling|modelling|creation)",
    ),  # fmt: skip
    _p(
        "documents",
        "документ текстов офіс документи docx$ word$ document office texto documento "
        "dokument büro buero bureautique ufficio birou kancel dokumentų biuro escritorio",
        categories=("WordProcessor",),
        text=r"word processor|(office|productivity) suite",
    ),  # fmt: skip
    _p(
        "spreadsheets",
        "таблиц spreadsheet excel$ xlsx$ hoja calculo arkusz tabellenkalk *tabellen tableur "
        "foglio calcul$ tabelar tabulk skaičiuokl skaiciuokl fulls calcul kalkulu planilha folha",
        categories=("Spreadsheet",),
        text=r"spreadsheet|(office|productivity) suite",
    ),  # fmt: skip
    _p(
        "presentations",
        "презентац слайд presentation presentac presentaz prezentac prezentacj prezentar "
        "präsentat praesentat présentat diapo slides apresenta aurkezpen",
        categories=("Presentation",),
        text=r"presentations?|(office|productivity) suite",
    ),  # fmt: skip
    _p(
        "pdf",
        "pdf$ pdfs pdfow",
        text=r"\bpdfs?\b",
    ),  # fmt: skip
    _p(
        "notes",
        "нотат замітк занотов note$ notes notas notat notiz notizen appunti notițe notite "
        "poznámk poznamk užraš uzras ohar anotac notatk",
        text=r"\bnotes?\b|note[- ]taking",
    ),  # fmt: skip
    _p(
        "passwords",
        "парол password contraseñ hasł hasel passwort kennwort *kennwort *passwort *passwörter "
        "mot$ passe parole$ parol hesl slaptažod slaptazod contrasen contrasinal pasahitz senha",
        text=r"password (manager|safe|vault)|manage (your )?passwords",
    ),  # fmt: skip
    _p(
        "vpn",
        "vpn$",
        text=r"\bvpn\b",
    ),  # fmt: skip
    _p(
        "messaging",
        "месендж чат листуван спілкува повідомлен messag messenger chat mensaj mensaxe mensagem "
        "wiadomo czat komunikator nachricht messagerie messaggi mesaj zpráv zprav žinut zinut "
        "missatg mezu conversa",
        categories=("InstantMessaging", "Chat"),
        text=r"\b(messenger|messaging|chat client)\b",
    ),  # fmt: skip
    _p(
        "video calls",
        "відеодзвін дзвін відеоконферен videocall videollamad videoconf videokonferen "
        "wideorozm *anruf visio videochiam videochiamat videoapel videohovor vaizdo "
        "videotruc videochamad bideodei call$ calls llamad",
        categories=("VideoConference", "Telephony"),
        text=r"video (calls?|conferenc\w+|meetings?)",
    ),  # fmt: skip
    _p(
        "mail",
        "пошт пошти email mail$ correo poczt *mail courriel posta posti correu correio "
        "elektron pašt",
        categories=("Email",),
        text=r"\be-?mail client\b",
    ),  # fmt: skip
    _p(
        "web browsing",
        "браузер browser navegador przeglądark przegladark navigateur navigator prohlížeč "
        "prohlizec naršykl narsykl nabigatzaile",
        categories=("WebBrowser",),
        text=r"web browser",
    ),  # fmt: skip
    _p(
        "torrents",
        "торент торрент torrent bittorrent",
        text=r"torrent",
    ),  # fmt: skip
    _p(
        "archives",
        "архів archiv archive zip$ rar$ 7z$ comprim descomprim rozpak spakow entpack komprim "
        "décompress decompress arxiu artxibo arquiv",
        categories=("Archiving",),
        text=r"\barchive (manager|tool)\b|compress(ed)? (files|archives)",
    ),  # fmt: skip
    _p(
        "calculator",
        "калькулятор calculator calculadora kalkulator taschenrechner calculatrice "
        "calcolatrice kalkulačk kalkulack skaičiuotuv skaiciuotuv kalkulagailu",
        categories=("Calculator",),
        text=r"calculator",
    ),  # fmt: skip
    _p(
        "programming",
        "програмуван кодув код$ коду programming coding code$ programar programacion "
        "programowan programmier programmation programmazione programare programov "
        "programav programació programazi programação",
        categories=("IDE",),
        text=r"code editor|\bide\b",
    ),  # fmt: skip
    _p(
        "e-books",
        "книжк книжо книг читалк ebook e-book book$ books libro książk ksiazk bücher buecher "
        "livre libri cărți carti knih knyg llibre liburu livro epub$",
        text=r"e-?books?|\bepub\b",
    ),  # fmt: skip
    _p(
        "camera",
        "камер вебкамер camera webcam cámara camara kamer aparat cam$",
        text=r"\b(camera|webcam)\b",
    ),  # fmt: skip
    _p(
        "scanning",
        "сканув сканер scan escan skan numéris numeris scansion scanare skenov nuskaity "
        "eskane digitaliz",
        categories=("Scanning",),
        text=r"\bscan(ner|ning)?\b",
    ),  # fmt: skip
    _p(
        "maps",
        "карти карту мапи мапу навігац map$ maps mapa mapas mapy karte karten carte cartes "
        "mappa mappe hartă harta hărți žemėlap zemelap",
        categories=("Maps",),
        text=r"\b(maps?|navigation)\b",
    ),  # fmt: skip
    _p(
        "finance",
        "бюджет фінанс витрат бухгалт budget finance finanz finanz dinero gastos contabil "
        "pieniądz pieniadz wydatk księgow ausgaben buchhalt dépense depense spese bani "
        "cheltuiel peníz peniz výdaj vydaj pinig išlaid despes diru gastu dinheiro",
        categories=("Finance",),
        text=r"\b(budget|accounting|expenses|personal finance)\b",
    ),  # fmt: skip
    _p(
        "chess",
        "шах chess ajedrez szach schach échecs echecs scacch șah sah$ šach sach escacs xadrez xake",
        text=r"\bchess\b",
    ),  # fmt: skip
    _p(
        "games",
        "гра$ гру$ ігри ігор іграшк game games juego juegos gra$ gry$ gier spiel *spiele jeu "
        "jeux gioco giochi joc jocuri jocs hra$ hry$ hru$ žaid zaid xogo joko jogo",
        categories=("Game",),
    ),  # fmt: skip
    _p(
        "language learning",
        "вивч вчит learn aprend uczy ucz nauk lern apprend impar învăț invat učen ucen "
        "učit ucit mokyt ikas",
        "мов language idioma języ jezy sprach langue lingu limb jazyk kalb llengu lingua "
        "hizkuntz anglais inglés ingles англійськ english испан",
        text=r"(learn|practi[cs]e)\b.{0,30}\blanguages?|vocabulary|flash ?cards",
    ),  # fmt: skip
    _p(
        "backup",
        "резерв backup copia seguridad zapasow sicherung *sicherung sauvegard rezerv zálo "
        "zalo atsargin còpia copia segurtasun",
        text=r"\bbackups?\b|back[- ]up",
    ),  # fmt: skip
    _p(
        "virtual machines",
        "віртуаль virtual wirtualn virtuel virtuál virtualn birtual",
        categories=("Emulator+System",),
        text=r"virtual machines?|virtuali[sz]ation",
    ),  # fmt: skip
    _p(
        "remote desktop",
        "віддален remote remoto zdaln *fernzugriff fernwart distance distanza distanță "
        "vzdálen vzdalen nuotolin remot urrun",
        categories=("RemoteAccess",),
        text=r"remote (desktop|access|control)",
    ),  # fmt: skip
)


def _said(stem: str, word: str) -> bool:
    if stem.endswith("$"):
        return word == stem[:-1]
    if stem.startswith("*"):
        return stem[1:] in word
    return word.startswith(stem)


def purposes(query: str) -> list[Purpose]:
    """The purposes a request names."""
    asked = words(query)
    return narrowest(
        [
            p
            for p in PURPOSES
            if all(any(_said(s, w) for s in group for w in asked) for group in p.said)
        ]
    )


# Purposes that only say what kind of thing: "a chess game", "scan documents".
_BROAD = frozenset({"games", "documents"})


def narrowest(found: list[Purpose]) -> list[Purpose]:
    """Without the broad purposes, when a narrower one is named beside them."""
    drop = set(_BROAD)
    if any(p.name == "video conversion" for p in found):
        drop.add("archives")  # "compress a video" is no zip archive
    return [p for p in found if p.name not in drop] or found


def serves(component: Component, purpose: Purpose) -> bool:
    categories = {c.casefold() for c in component.categories}
    if any(categories.issuperset(group) for group in purpose.categories):
        return True
    if not purpose.text:
        return False
    about = " ".join([component.name(), component.summary(), *component.keywords])
    return re.search(purpose.text, about, re.IGNORECASE) is not None


def strength(component: Component, purposes: list[Purpose]) -> int:
    """How plainly an app says it serves one of these: 0 in its name, 1 in its summary,
    2 only in its keywords or categories. Orders apps that are otherwise equal."""
    for place, said in enumerate((component.name(), component.summary())):
        if any(p.text and re.search(p.text, said, re.IGNORECASE) for p in purposes):
            return place
    return 2
