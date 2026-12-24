# SPDX-License-Identifier: GPL-3.0-or-later
"""Words and fixed sentences of the settings and backup follow-ups of ``gloxi.secretary``.

Four small recipes that the model got wrong in the dialog bench (issue #700):

* the colour theme ("turn on the dark theme"), which remembers what the settings were;
* "put it back as it was", which gives those settings back with ``restore``;
* "try again" after the person said no, which Gloxi does not do, and says so;
* "how much space did the backup take", which reads the backup status.

Like the other recipes, Gloxi makes the calls itself and says the result in fixed
sentences; the model is not asked at all. Stems are folded when the module is imported.
"""

from __future__ import annotations

from gloxi.tools import _fold


def _folded(stems: tuple[str, ...]) -> tuple[str, ...]:
    return tuple(_fold(stem) for stem in stems)


THEME = _folded((
    "тем", "theme", "tema", "motyw", "tryb", "design", "modus", "thème", "motiv", "režim",
    "mode", "modo", "gai$", "mod$", "aparen",
))  # fmt: skip
DARK = _folded((
    "темн", "dark", "oscur", "ciemn", "dunk", "sombre", "scur", "întunec", "tmav", "tams",
    "fosc", "escur", "ilun",
))  # fmt: skip
LIGHT = _folded((
    "світл", "light", "claro", "clar", "jasn", "hell", "clair", "chiar", "luminos", "luminoas",
    "světl",
    "šviesi", "argi", "luz",
))  # fmt: skip
# "Night light" is another setting.
NIGHT = _folded((
    "night", "ніч", "noch", "nocn", "nuit", "notte", "noapte", "noc$", "nakt", "nit$", "gau",
    "nocturn", "noite",
))  # fmt: skip
RETRY = _folded((
    "знов", "ще$", "again", "otra$", "nuevo", "jeszcze", "ponown", "nochmal", "erneut", "wieder",
    "encore", "nouveau", "nuovo", "ancora", "nou$", "încă", "znovu", "ještě", "opět", "naujo",
    "vegada", "outra$", "novamente", "berriz", "berriro", "behin", "dar$", "спроб", "try",
    "intent", "spróbuj", "versuch", "essaie", "riprov", "încerc", "zkus", "pabandyk", "prova",
    "tenta", "saiatu",
))  # fmt: skip
UNDO = _folded((
    "поверн", "верни", "скас", "назад", "undo", "revert", "back$", "estaba", "antes$",
    "przywr", "cofn", "poprzedn", "zurück", "rückgängig", "vorher", "avant", "annul",
    "rétabl", "reviens", "prima$", "indietro", "ripristin", "rimett", "annull", "anul", "revino",
    "inapoi",
    "vrať", "vrat", "původn", "grąžin", "buvo$", "atšauk", "abans", "desf", "restaur",
    "estava", "voltar", "volta", "itzuli", "lehengo",
))  # fmt: skip
SIZE = _folded((
    "скільк", "розмір", "місц", "how$", "space", "size", "big$", "large", "cuánt", "cuant",
    "espacio", "tamaño", "ocup", "ile$", "miejsc", "rozmiar", "zajęł", "wie$", "platz",
    "größe", "grosse", "combien", "place$", "espace", "taille", "poids", "quant", "spazio",
    "dimension", "occup", "cât", "spațiu", "mărime", "dimensiun", "kolik", "místa", "velikost",
    "zabír", "kiek", "vietos", "dydis", "užėm", "espai", "mida", "canto", "espazo", "zenbat",
    "toki", "tamaina", "okupatu", "espaço", "tamanho", "bytes", "gb$", "mb$",
))  # fmt: skip

# "Make a copy of Documents": a backup of the person's folders, not a cloud setting.
MAKE = _folded((
    "зроби", "створ", "make", "create", "haz", "hacer", "zrób", "mach", "fais", "fai$", "fă",
    "udělej", "padaryk", "fes$", "egin", "faz", "do$",
))  # fmt: skip
COPY = _folded((
    "коп", "cop", "kop", "còpia", "cópia",
))  # fmt: skip
FOLDER = _folded((
    "документ", "document", "dokument", "завантаж", "download", "pobran", "descarg", "herunter",
    "télécharg", "scaric", "stahov", "atsisiunt", "зображ", "фото", "pictur", "imág", "foto",
    "music", "музик", "muzi", "carpeta", "folder", "тек", "pasta",
))  # fmt: skip
# A copy to somewhere else is not a backup of the folder.
ELSEWHERE = _folded((
    "usb", "флеш", "диск", "disk", "drive", "pendrive", "хмар", "cloud", "nube", "chmur",
    "wolke", "nuage", "nuvola",
))  # fmt: skip

_KEYS = (
    "backup_size", "backup_size_none", "scheme_dark", "scheme_light", "settings_restored",
    "denied_again", "need_undo", "not_changed", "copy_started",
)  # fmt: skip

_TEXTS: dict[str, tuple[str, ...]] = {
    "uk": (
        "Остання копія займає {size}.",
        "Копії ще не бачу, тож розміру не знаю.",
        "Темна тема тепер увімкнена.",
        "Світла тема тепер увімкнена.",
        "Налаштування повернуті, як були.",
        "На це раніше була відмова, тому я не пробую знову. Якщо рішення змінилося, скажи "
        "повністю, що зробити, і я запитаю ще раз.",
        "Не знаю, що саме повертати.",
        "Не вдалося змінити це налаштування.",
        "Я запустив копію, як ти просив.",
    ),
    "en": (
        "The last backup takes {size}.",
        "I see no backup yet, so I do not know the size.",
        "The dark theme is now on.",
        "The light theme is now on.",
        "The settings are back as they were.",
        "You said no to that earlier, so I have not tried again. If you changed your mind, ask "
        "me in full what to do and I will ask again.",
        "I do not know what to put back.",
        "I could not change that setting.",
        "I started a backup, as you asked.",
    ),
    "es": (
        "La última copia ocupa {size}.",
        "Aún no veo ninguna copia, así que no sé el tamaño.",
        "El tema oscuro está activado.",
        "El tema claro está activado.",
        "Los ajustes han vuelto a como estaban.",
        "Antes dijiste que no, así que no lo he intentado de nuevo. Si has cambiado de idea, "
        "pídemelo completo y te preguntaré otra vez.",
        "No sé qué debo devolver.",
        "No pude cambiar ese ajuste.",
        "He iniciado una copia, como me pediste.",
    ),
    "pl": (
        "Ostatnia kopia zajmuje {size}.",
        "Nie widzę jeszcze żadnej kopii, więc nie znam rozmiaru.",
        "Ciemny motyw jest teraz włączony.",
        "Jasny motyw jest teraz włączony.",
        "Ustawienia wróciły do poprzedniego stanu.",
        "Wcześniej padła odmowa, więc nie próbuję ponownie. Jeśli decyzja się zmieniła, "
        "powiedz w całości, co zrobić, a zapytam jeszcze raz.",
        "Nie wiem, co mam przywrócić.",
        "Nie udało się zmienić tego ustawienia.",
        "Uruchomiłem kopię zapasową, tak jak prosiłeś.",
    ),
    "de": (
        "Die letzte Sicherung belegt {size}.",
        "Ich sehe noch keine Sicherung, also kenne ich die Größe nicht.",
        "Das dunkle Design ist jetzt an.",
        "Das helle Design ist jetzt an.",
        "Die Einstellungen sind wieder wie vorher.",
        "Du hast das vorhin abgelehnt, deshalb versuche ich es nicht noch einmal. Wenn du es "
        "dir anders überlegt hast, sag mir vollständig, was ich tun soll, dann frage ich erneut.",
        "Ich weiß nicht, was ich zurücksetzen soll.",
        "Ich konnte diese Einstellung nicht ändern.",
        "Ich habe eine Sicherung gestartet, wie du es wolltest.",
    ),
    "fr": (
        "La dernière sauvegarde occupe {size}.",
        "Je ne vois pas encore de sauvegarde, donc je ne connais pas la taille.",
        "Le thème sombre est maintenant activé.",
        "Le thème clair est maintenant activé.",
        "Les réglages sont revenus comme avant.",
        "Tu as refusé cela tout à l'heure, donc je n'ai pas réessayé. Si tu as changé d'avis, "
        "redis-moi en entier ce qu'il faut faire et je redemanderai.",
        "Je ne sais pas ce qu'il faut remettre.",
        "Je n'ai pas pu changer ce réglage.",
        "J'ai lancé une sauvegarde, comme tu l'as demandé.",
    ),
    "it": (
        "L'ultimo backup occupa {size}.",
        "Non vedo ancora nessun backup, quindi non so la dimensione.",
        "Il tema scuro è ora attivo.",
        "Il tema chiaro è ora attivo.",
        "Le impostazioni sono tornate com'erano.",
        "Prima hai detto di no, quindi non ho riprovato. Se hai cambiato idea, dimmi per "
        "intero cosa fare e chiederò di nuovo.",
        "Non so cosa devo ripristinare.",
        "Non sono riuscito a cambiare questa impostazione.",
        "Ho avviato un backup, come hai chiesto.",
    ),
    "ro": (
        "Ultima copie ocupă {size}.",
        "Nu văd încă nicio copie, deci nu știu dimensiunea.",
        "Tema întunecată este acum activă.",
        "Tema luminoasă este acum activă.",
        "Setările au revenit cum erau.",
        "Ai refuzat asta mai devreme, așa că nu am mai încercat. Dacă te-ai răzgândit, spune-mi "
        "complet ce să fac și voi întreba din nou.",
        "Nu știu ce să readuc.",
        "Nu am putut schimba această setare.",
        "Am pornit o copie de siguranță, cum ai cerut.",
    ),
    "cs": (
        "Poslední záloha zabírá {size}.",
        "Zatím nevidím žádnou zálohu, takže velikost neznám.",
        "Tmavý motiv je nyní zapnutý.",
        "Světlý motiv je nyní zapnutý.",
        "Nastavení je zpět tak, jak bylo.",
        "Dříve to bylo odmítnuto, proto to zkoušet znovu nebudu. Pokud se rozhodnutí změnilo, "
        "řekni mi celé, co mám udělat, a zeptám se znovu.",
        "Nevím, co mám vrátit.",
        "Toto nastavení se mi nepodařilo změnit.",
        "Spustil jsem zálohu, jak jsi chtěl.",
    ),
    "lt": (
        "Paskutinė kopija užima {size}.",
        "Kopijos dar nematau, todėl dydžio nežinau.",
        "Tamsioji tema dabar įjungta.",
        "Šviesioji tema dabar įjungta.",
        "Nustatymai grąžinti, kaip buvo.",
        "Anksčiau buvo atsisakyta, todėl daugiau nebandau. Jei sprendimas pasikeitė, pasakyk "
        "visą prašymą ir aš paklausiu dar kartą.",
        "Nežinau, ką grąžinti.",
        "Nepavyko pakeisti šio nustatymo.",
        "Paleidau atsarginę kopiją, kaip prašei.",
    ),
    "ca": (
        "L'última còpia ocupa {size}.",
        "Encara no veig cap còpia, així que no sé la mida.",
        "El tema fosc està activat.",
        "El tema clar està activat.",
        "Els ajustos han tornat a com estaven.",
        "Abans has dit que no, així que no ho he provat de nou. Si has canviat d'idea, demana-ho "
        "sencer i et tornaré a preguntar.",
        "No sé què he de tornar.",
        "No he pogut canviar aquest ajust.",
        "He iniciat una còpia de seguretat, com has demanat.",
    ),
    "gl": (
        "A última copia ocupa {size}.",
        "Aínda non vexo ningunha copia, así que non sei o tamaño.",
        "O tema escuro está activado.",
        "O tema claro está activado.",
        "Os axustes volveron a como estaban.",
        "Antes dixeches que non, así que non o tentei de novo. Se cambiaches de idea, pídemo "
        "completo e preguntarei outra vez.",
        "Non sei que debo devolver.",
        "Non puiden cambiar este axuste.",
        "Iniciei unha copia de seguridade, como pediches.",
    ),
    "eu": (
        "Azken kopiak {size} hartzen ditu.",
        "Oraindik ez dut kopiarik ikusten, beraz ez dakit tamaina.",
        "Gai iluna aktibatuta dago orain.",
        "Gai argia aktibatuta dago orain.",
        "Ezarpenak lehen bezala daude berriro.",
        "Lehen ezetz esan zenuen, beraz ez dut berriro saiatu. Iritziz aldatu baduzu, eskatu "
        "osorik eta berriro galdetuko dut.",
        "Ez dakit zer itzuli behar dudan.",
        "Ezin izan dut ezarpen hori aldatu.",
        "Babeskopia bat hasi dut, eskatu bezala.",
    ),
    "pt": (
        "A última cópia ocupa {size}.",
        "Ainda não vejo nenhuma cópia, por isso não sei o tamanho.",
        "O tema escuro está ativado.",
        "O tema claro está ativado.",
        "As definições voltaram a ser como eram.",
        "Você disse não antes, por isso não tentei de novo. Se mudou de ideia, peça por "
        "inteiro o que fazer e eu pergunto outra vez.",
        "Não sei o que devo repor.",
        "Não consegui alterar essa definição.",
        "Iniciei uma cópia de segurança, como pediu.",
    ),
}

SAY: dict[str, dict[str, str]] = {
    lang: dict(zip(_KEYS, row, strict=True)) for lang, row in _TEXTS.items()
}
SAY["ca@valencia"] = SAY["ca"]


# Whole words of the follow-ups above, by language (see ``secretary_quick.hinted_language``):
# "ahora déjalo como estaba" has none of the words the general guess counts.
HINT_WORDS = {
    "uk": "тему темну темна світлу світла тема поверни було раніше скільки місця зайняла копія "
    "розмір ще раз спробуй увімкни вимкни",
    "en": "theme dark light put back was undo much space size take took again try turn",
    "es": "haz hacer documentos tema oscuro claro déjalo estaba como ahora cuánto espacio "
    "ocupó copia otra vez "
    "inténtalo actívalo desactívalo",
    "pl": "motyw ciemny jasny ciemnym przywróć było miejsca zajęła kopia ile jeszcze raz spróbuj "
    "włącz",
    "de": "design dunkel hell zurück vorher wie viel platz größe sicherung nochmal versuch schalte",
    "fr": "thème sombre clair remets comme avant combien place sauvegarde encore essaie active",
    "it": "tema scuro chiaro rimetti com'era quanto spazio backup ancora riprova attiva",
    "ro": "tema întunecată luminoasă pune înapoi cum era cât spațiu copie încă odată încearcă "
    "activează",
    "cs": "motiv tmavý světlý vrať jak bylo kolik místa záloha ještě jednou zkus zapni",
    "lt": "tema tamsią šviesią grąžink kaip buvo kiek vietos kopija dar kartą pabandyk įjunk",
    "ca": "tema fosc clar torna com estava quant espai còpia una altra vegada prova activa",
    "gl": "tema escuro claro déixao como estaba canto espazo copia outra vez proba activa",
    "eu": "gaia iluna argia itzuli lehen bezala zenbat toki kopia berriro saiatu aktibatu",
    "pt": "tema escuro claro volta como estava quanto espaço cópia outra vez tenta ativa",
}
