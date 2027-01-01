# SPDX-License-Identifier: GPL-3.0-or-later
"""What Gloxi tells on its own, on the schedule the person set.

"Щоранку о 8:00 показуй мені дайджест", "Every morning at 8 give me the
briefing", "Cada mañana a las 8 el resumen del día": Gloxi keeps the time in a
small file of its own and, once a day after that time, tells the person the
morning digest (``gloxi.morning_digest``) in the open window, with no model in
between. "Stop the daily digest" turns it off. Nothing is set by itself: the
schedule exists only after the person asked for it, in their own words.

The same goes for a weekly check of the disk and the backups ("every Monday
at 10 check the disk and the backups"), for quiet hours ("quiet hours from 22
to 7") and for quiet weekends ("no notifications on weekends"). In quiet time
nothing on the schedule is told: the digest moves to the end of the quiet
hours, the weekly check waits until Gloxi may speak again. Reminders are not
touched: the person gave each its own time.

The requests are read with fixed word lists, like the digest's own; what is
told comes from read-only calls through Sandro, so it asks for nothing the
person has not already allowed.

Off until measured: ``[tools] schedule`` or ``GLOXI_SCHEDULE``.
"""

from __future__ import annotations

import json
import os
import re
import tempfile
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from pathlib import Path

from gloxi import digest_direct, morning_digest, tidy_flow
from gloxi.tools import (
    CALENDAR_TOOL,
    MAIL_TOOL,
    REMINDERS_TOOL,
    WEATHER_TOOL,
    _fold,
    _folded_words,
    _has,
    plain_line,
)

FILE_NAME = "schedule.json"
# A digest missed because the computer was off is still told until this hour
# after its time, then it waits for tomorrow: a "good morning" at night is noise.
GRACE_HOURS = 5
MAX_WORDS = 16

# Folded stems; "$" = the whole word.
_EVERY = (
    "щоранк", "щодня", "кожн", "every", "daily", "each", "cada", "todos$", "todas$", "toda$",
    "codzien",
    "jeden$", "jede$", "taglich", "chaque", "tous$", "ogni", "tutti$", "tutte$", "cada$",
)  # fmt: skip
_OFF = (
    "не$", "більше", "скасуй", "вимкн", "прибер", "перестан", "припин", "stop", "cancel",
    "disable", "remove", "no$", "dejar", "desactiv", "cancela", "quita", "przestan", "wylacz",
    "anuluj", "nicht$", "nie$", "abbestell", "deaktiv", "arret", "annul", "desactiv", "smetti",
    "annulla", "disattiv", "deten", "pare", "cancele", "desativ", "atura", "cancel", "wyłacz",
)  # fmt: skip
_EVERY = tuple(_fold(s) for s in _EVERY)
_OFF = tuple(_fold(s) for s in _OFF)
_HOUR = re.compile(r"(?<![\d:.])([01]?\d|2[0-3])(?:[:.h]([0-5]\d))?(?![\d])")
_HOUR_WORDS = (
    "о$", "об$", "at$", "a$", "las$", "la$", "um$", "à$", "alle$", "às$", "o$", "godz$",
    "godzinie$", "uhr$", "h$", "les$", "kl$",
)  # fmt: skip


def _rx(pattern: str) -> re.Pattern[str]:
    """A pattern for folded text (lower case, no accents); only lower-case escapes."""
    return re.compile(_fold(pattern))


# "Quiet hours" by name, and the wider "do not disturb": the latter alone is
# also the desktop's own switch, so it counts only with two hours beside it.
_HOURS_NAMED = _rx(
    r"тих(і|их) годин|quiet hours|horas de silencio|horas tranquilas|cich(e|ych) godzin|ruhezeit"
    r"|ruhige stunden|heures (calmes|de silence)|ore di silenzio|hores de silenci"
)
_DISTURB = _rx(
    r"не турбу|do not disturb|don.?t disturb|no (me )?molest|nie przeszkadz|nicht storen"
    r"|stor mich nicht|ne (pas )?(me )?derange|non disturb|nao (me )?incomod|no (em )?molest"
)
_ONCE = _rx(
    r"\b(сьогодні|завтра|today|tonight|tomorrow|hoy|dzis|dzisiaj|jutro|heute|aujourd|demain|oggi"
    r"|domani|hoje|amanha|avui|dema)\b"
)
_CANCEL = _rx(
    r"\b(скасуй|вимкн|прибер|припин|перестан|більше не|stop|cancel|disable|remove|turn off"
    r"|no more|desactiv|quita|przestan|wyłacz|anuluj|ausschalt|abbestell|deaktiv|arrete|annul"
    r"|smetti|disattiv|desativ|deten|atura)"
)
_WEEKEND = _rx(
    r"вихідн|week.?end|fin(es)? de semana|fine settimana|fim de semana|caps? de setmana"
    r"|wochenende"
)
_NOTIFY = _rx(
    r"сповіщ|турбу|тихі вихідн|notif|notify|disturb|quiet week|avis|powiadom|przeszkadz"
    r"|benachrichtig|storen|sollicit|previen|prevenir|derange|avvis|incomod|molest|powiadam"
)
_SILENCE = _rx(
    r"\b(не|без|тих\w*|no|not|don|dont|off|without|quiet|sin|bez|nie|kein\w*|nicht|pas|sans|non"
    r"|nao|sem|sense|niente|nessun\w*|cich\w*|ruhig\w*|calme\w*|silenz\w*|silenci\w*)\b"
)
_ALSO = _rx(
    r"\bі (на|у|в) вихідн|\b(також|теж|знову|увімкни|too|again|as well|turn on|enable|tambien"
    r"|też|auch|aussi|anche|tambem|també)\b"
)
_CHECK = _rx(
    r"\b(перевір|check|revis|comprueb|comprob|sprawd|pruf|prufung|uberpruf|verifi|controll"
    r"|comprov)"
)
_SUBJECT = _rx(
    r"\b(диск|копі|disk|disc\b|backup|copia|copie|copi[ae]s|dysk|kopi|festplatte|sicherung"
    r"|disque|sauvegard|disco)"
)
_WEEKLY = _rx(
    r"щотижн|що(понеділ|вівтор|серед|четвер|п.?ятниц|субот|неділ)"
    r"|\b(weekly|cotygodn|wochentlich|montags|dienstags|mittwochs|donnerstags|freitags|samstags"
    r"|sonntags|hebdomad|settimanal|semanal|setmanal)"
    r"|\b(every|each|cada|co|w kazd\w*|jede[nr]?|chaque|tous les|toutes les|ogni|toda|todas|todo"
    r"|todos|tots els|cada) "
)
_WEEK = _rx(r"тижн|week|semana|tydzie|tygod|woche|semaine|hebdo|settiman|setman")
# Monday first, as in ``date.weekday()``.
_DAYS = tuple(
    _rx(rf"\b(?:що)?(?:{stems})")
    for stems in (
        "понеділ|monday|lunes|poniedział|montag|lundi|lunedi|segunda|dilluns",
        "вівтор|tuesday|martes|wtorek|wtorki|dienstag|mardi|martedi|terca|dimarts",
        r"серед[уаи]\b|wednesday|miercoles|srod[aey]|mittwoch|mercredi|mercoledi|quarta|dimecres",
        "четвер|thursday|jueves|czwart|donnerstag|jeudi|giovedi|quinta|dijous",
        "п.?ятниц|friday|viernes|piate?k|freitag|vendredi|venerdi|sexta|divendres",
        "субот|saturday|sabado|sobot|samstag|samedi|sabato|dissabte",
        "неділ|sunday|domingo|niedziel|sonntag|dimanche|domenica|diumenge",
    )
)
# The words such a request is made of, nine languages. A message with any other
# word (a name, "meeting", "this weekend", "how many", "write to") is about
# something else and goes on to the rest of Gloxi: these rules stand before the
# mail and the secretary, so they take only a plain order about Gloxi's own
# telling. Folded at import; "don't" and "cancel·la" are two words each.
_WORDS = frozenset(
    _fold(
        """
    gloxi глоксі будь ласка please por favor bitte proszę prosze
    s il te plaît vous per favore si us plau

    тихі тихих години годин з зі із до о об від і а та у в на по не без більше мене мені
    турбуй турбувати сповіщай сповіщати сповіщень сповіщення надсилай надсилати показуй
    показувати дайджест вимкни увімкни скасуй прибери припини перестань також теж знову
    вихідні вихідних вихідними ранку вечора ночі щодня щоночі кожного кожен кожної день ніч
    щотижня щотижневу щотижнева щотижневий щотижневої перевірку перевірка перевіряй
    перевіряти перевір диск диска диску диски й копії копій копію резервні резервних
    щопонеділка щовівторка щосереди щочетверга щоп ятниці щосуботи щонеділі

    quiet hours from to till until at on and the a my me do not don t no any notify notification
    notifications disturb send show digest turn off on enable disable stop cancel remove again
    too as well also every day night daily each weekly week weekend weekends am pm in morning
    evening check backup backups disk disks monday tuesday wednesday thursday friday saturday
    sunday mondays tuesdays wednesdays thursdays fridays saturdays sundays of

    horas de silencio tranquilas del el la las los a y no me molestes moleste molestar
    avisa avisame avises envies notificaciones fin fines semana tambien cada dia noche
    desactiva quita cancela revisa revisar comprueba revisión copias copia disco lunes martes
    miércoles jueves viernes sábado domingo semanal

    ciche cichych godziny godzin od do w we i oraz nie przeszkadzaj mi mnie powiadamiaj
    powiadomień powiadomienia wysyłaj weekend weekendy też codziennie noc wyłącz włącz anuluj
    sprawdź sprawdzaj sprawdzanie cotygodniowe co tydzień dysk kopie kopii zapasowe każdy
    każdą każda poniedziałek wtorek środę czwartek piątek sobotę niedzielę

    ruhezeit ruhige stunden von bis um uhr und am im nicht stören störe mich kein keine
    benachrichtigungen benachrichtigen wochenende auch ausschalten aus abbestellen
    deaktivieren jeden jede woche wöchentlich wöchentliche prüfung prüfe prüfen festplatte
    sicherung sicherungen montag dienstag mittwoch donnerstag freitag samstag sonntag

    heures calmes silence de à h et ne pas me dérange déranger envoie notifications le la les
    week end préviens moi aussi désactive arrête annule chaque semaine hebdomadaire vérifie des
    vérification disque sauvegarde sauvegardes lundi mardi mercredi jeudi vendredi samedi
    dimanche

    ore di silenzio dalle alle e non disturbare disturbarmi disturbami niente nessuna notifiche
    mandare mandarmi avvisami anche nel fine settimana disattiva annulla ogni controlla
    controllo settimanale il i dei del disco backup lunedì martedì mercoledì giovedì venerdì
    sabato domenica

    das às ao e não incomodes incomodar sem notificações fim semana avisa também desativa toda
    cancela todas as semanas verifica verificação semanal o cópias segunda terça quarta quinta
    sexta feira

    hores silenci els les no em molestis molestar sense notificacions cap setmana avisa també
    desactiva cada comprova comprovació setmanal disc còpies cancel m dilluns dimarts dimecres
    dijous divendres dissabte diumenge

    завантаження завантажень завантаженнях завантаженні пропонуй пропонувати запропонуй
    розібрати розбери прибирання прибирати прибери щотижневе тек теки

    downloads download folder suggest offer propose tidy tidying up clean cleaning sort sorting

    descargas descarga propón proponer sugiere ordenar ordena limpiar limpieza carpeta

    pobrane pobranych pobranymi zaproponuj proponuj posprzątać posprzątaj porządki porządek

    schlage schlag vor vorschlagen aufräumen aufzuräumen aufräumens wöchentliches der die
    angebot ordner

    téléchargements téléchargement propose proposer ranger range rangement dossier

    download scaricati proponi proporre riordinare riordina riordino

    transferências transferencia sugere sugerir propõe organizar organiza limpeza arrumar pasta

    baixades proposa proposar suggereix endreçar endreça neteja carpeta

    щоранку зранку вранці ранковий ранковим щоденний щоденного щоденну дайджесту брифінг зведення
    підсумок огляд дня роби зроби готуй приготуй давай присилай розказуй розповідай сьогодні що

    morning briefing summary overview give tell make prepare what is today s schedule

    mañana mañanas resumen diario día hoy dame muéstrame enséñame envíame cuéntame haz prepara

    rano poranne poranny codzienne podsumowanie dnia zestawienie pokazuj pokaż przysyłaj dawaj mów
    przygotuj rób dziś

    morgen morgens übersicht tagesübersicht zusammenfassung tägliche zeig zeige mir sende schick
    gib mach des tages heute

    matin bilan résumé quotidien jour du donne montre envoie fais aujourd hui

    mattina riepilogo giornaliero giorno dammi mostra mandami inviami fammi prepara oggi

    manhã manhãs resumo diário dia dá envia faz prepara hoje

    matí matins resum diari dona mostra envia fes prepara avui
    """
    ).split()
)
_DOWNLOADS = _rx(rf"\b({'|'.join(tidy_flow.DOWNLOAD_STEMS)})")
_TIDY = _rx(
    rf"\b({'|'.join(tidy_flow.TIDY_STEMS)}|пропон|запропон|suggest|offer|propos|propon|propo"
    r"|zaproponuj|vorschl|schlag|sugg|suger|porzad|posprz|rangement|limpiez|limpeza|riordin)"
)
_EVERY_DAY = _rx(r"щодня|щоночі|кожн|every|daily|cada|codziennie|jede|chaque|ogni|todos|todas")
_CHECK_AT = time(10, 0)  # a weekly check asked for without a day or a time: Monday, 10:00

SAY: dict[str, dict[str, str]] = {
    "uk": {
        "set": (
            "Гаразд, щодня о {time} розкажу, що на сьогодні. Вимкнути: «скасуй щоденний дайджест»."
        ),
        "off": "Щоденний дайджест вимкнено.",
        "none": "Щоденного дайджесту й не було.",
        "head": "Ранковий дайджест, {time}.",
    },
    "en": {
        "set": (
            "Done: every day at {time} I will tell you what is on today. "
            'Turn it off: "stop the daily digest".'
        ),
        "off": "The daily digest is off.",
        "none": "There was no daily digest.",
        "head": "Morning digest, {time}.",
    },
    "es": {
        "set": (
            "Hecho: cada día a las {time} te contaré lo de hoy. Para "
            "quitarlo: «cancela el resumen diario»."
        ),
        "off": "El resumen diario está desactivado.",
        "none": "No había ningún resumen diario.",
        "head": "Resumen de la mañana, {time}.",
    },
    "pl": {
        "set": (
            "Dobrze: codziennie o {time} powiem, co jest na dziś. "
            "Wyłączenie: „wyłącz codzienne podsumowanie”."
        ),
        "off": "Codzienne podsumowanie jest wyłączone.",
        "none": "Nie było codziennego podsumowania.",
        "head": "Poranne podsumowanie, {time}.",
    },
    "de": {
        "set": (
            "Gut: jeden Tag um {time} sage ich dir, was heute ansteht. "
            "Ausschalten: „tägliche Übersicht abbestellen“."
        ),
        "off": "Die tägliche Übersicht ist aus.",
        "none": "Es gab keine tägliche Übersicht.",
        "head": "Morgenübersicht, {time}.",
    },
    "fr": {
        "set": (
            "C'est fait : chaque jour à {time} je te dirai ce qu'il y a "
            "aujourd'hui. Pour l'arrêter : « arrête le bilan quotidien »."
        ),
        "off": "Le bilan quotidien est désactivé.",
        "none": "Il n'y avait pas de bilan quotidien.",
        "head": "Bilan du matin, {time}.",
    },
    "it": {
        "set": (
            "Fatto: ogni giorno alle {time} ti dirò cosa c'è oggi. Per "
            "toglierlo: «annulla il riepilogo giornaliero»."
        ),
        "off": "Il riepilogo giornaliero è disattivato.",
        "none": "Non c'era nessun riepilogo giornaliero.",
        "head": "Riepilogo del mattino, {time}.",
    },
    "pt": {
        "set": (
            "Feito: todos os dias às {time} digo-te o que há hoje. Para "
            "tirar: «cancela o resumo diário»."
        ),
        "off": "O resumo diário está desativado.",
        "none": "Não havia resumo diário.",
        "head": "Resumo da manhã, {time}.",
    },
    "ca": {
        "set": (
            "Fet: cada dia a les {time} t'explicaré què hi ha avui. Per "
            "treure'l: «cancel·la el resum diari»."
        ),
        "off": "El resum diari està desactivat.",
        "none": "No hi havia cap resum diari.",
        "head": "Resum del matí, {time}.",
    },
}

# Quiet hours, quiet weekends and the weekly check, added to the sentences above.
_MORE: dict[str, dict[str, str]] = {
    "uk": {
        "quiet_set": (
            "Гаразд: з {start} до {end} нічого за розкладом не показуватиму, твої "
            "нагадування прийдуть, як і раніше. Вимкнути: «вимкни тихі години»."
        ),
        "quiet_later": "Дайджест тепер покажу о {time}, коли тихі години скінчаться.",
        "quiet_off": "Тихі години вимкнено.",
        "quiet_none": "Тихих годин і не було.",
        "weekend_set": (
            "Гаразд: у суботу й неділю нічого за розкладом не показуватиму, твої "
            "нагадування прийдуть, як і раніше. Повернути: «сповіщай і на вихідних»."
        ),
        "weekend_off": "Те, що за розкладом, показуватиму й на вихідних.",
        "check_set": (
            "Гаразд, раз на тиждень ({day}, {time}) перевірю диск і копії. Вимкнути: "
            "«скасуй щотижневу перевірку»."
        ),
        "check_off": "Щотижневу перевірку вимкнено.",
        "check_none": "Щотижневої перевірки й не було.",
        "check_head": "Щотижнева перевірка диска й копій.",
        "check_fine": "Диск і копії в порядку.",
        "days": "понеділок вівторок середа четвер пʼятниця субота неділя",
    },
    "en": {
        "quiet_set": (
            "Done: from {start} to {end} I will tell nothing on the schedule; your "
            'reminders still come. Turn it off: "turn off quiet hours".'
        ),
        "quiet_later": "The digest now comes at {time}, when the quiet hours end.",
        "quiet_off": "Quiet hours are off.",
        "quiet_none": "There were no quiet hours.",
        "weekend_set": (
            "Done: on Saturday and Sunday I will tell nothing on the schedule; your "
            'reminders still come. To undo: "notify me on weekends too".'
        ),
        "weekend_off": "What is on the schedule comes on weekends too.",
        "check_set": (
            "Done: once a week ({day}, {time}) I will check the disk and the backups. "
            'Turn it off: "stop the weekly check".'
        ),
        "check_off": "The weekly check is off.",
        "check_none": "There was no weekly check.",
        "check_head": "Weekly check of the disk and the backups.",
        "check_fine": "The disk and the backups are fine.",
        "days": "Monday Tuesday Wednesday Thursday Friday Saturday Sunday",
    },
    "es": {
        "quiet_set": (
            "Hecho: de {start} a {end} no mostraré nada programado; tus recordatorios "
            "siguen llegando. Para quitarlo: «desactiva las horas de silencio»."
        ),
        "quiet_later": (
            "El resumen llegará ahora a las {time}, al terminar las horas de silencio."
        ),
        "quiet_off": "Las horas de silencio están desactivadas.",
        "quiet_none": "No había horas de silencio.",
        "weekend_set": (
            "Hecho: sábado y domingo no mostraré nada programado; tus recordatorios "
            "siguen llegando. Para volver: «avísame también el fin de semana»."
        ),
        "weekend_off": "Lo programado llegará también el fin de semana.",
        "check_set": (
            "Hecho: una vez por semana ({day}, {time}) revisaré el disco y las copias. "
            "Para quitarlo: «cancela la revisión semanal»."
        ),
        "check_off": "La revisión semanal está desactivada.",
        "check_none": "No había revisión semanal.",
        "check_head": "Revisión semanal del disco y las copias.",
        "check_fine": "El disco y las copias están bien.",
        "days": "lunes martes miércoles jueves viernes sábado domingo",
    },
    "pl": {
        "quiet_set": (
            "Dobrze: od {start} do {end} nie pokażę nic z harmonogramu; przypomnienia "
            "przyjdą jak dotąd. Wyłączenie: „wyłącz ciche godziny”."
        ),
        "quiet_later": "Podsumowanie pokażę teraz o {time}, po cichych godzinach.",
        "quiet_off": "Ciche godziny są wyłączone.",
        "quiet_none": "Nie było cichych godzin.",
        "weekend_set": (
            "Dobrze: w sobotę i niedzielę nie pokażę nic z harmonogramu; przypomnienia "
            "przyjdą jak dotąd. Powrót: „powiadamiaj też w weekendy”."
        ),
        "weekend_off": "To, co w harmonogramie, pokażę też w weekendy.",
        "check_set": (
            "Dobrze: raz w tygodniu ({day}, {time}) sprawdzę dysk i kopie. Wyłączenie: "
            "„anuluj cotygodniowe sprawdzanie”."
        ),
        "check_off": "Cotygodniowe sprawdzanie jest wyłączone.",
        "check_none": "Nie było cotygodniowego sprawdzania.",
        "check_head": "Cotygodniowe sprawdzenie dysku i kopii.",
        "check_fine": "Dysk i kopie są w porządku.",
        "days": "poniedziałek wtorek środa czwartek piątek sobota niedziela",
    },
    "de": {
        "quiet_set": (
            "Gut: von {start} bis {end} zeige ich nichts Geplantes; deine Erinnerungen "
            "kommen weiter. Ausschalten: „Ruhezeit ausschalten“."
        ),
        "quiet_later": "Die Übersicht kommt jetzt um {time}, nach der Ruhezeit.",
        "quiet_off": "Die Ruhezeit ist aus.",
        "quiet_none": "Es gab keine Ruhezeit.",
        "weekend_set": (
            "Gut: am Samstag und Sonntag zeige ich nichts Geplantes; deine Erinnerungen "
            "kommen weiter. Zurück: „auch am Wochenende benachrichtigen“."
        ),
        "weekend_off": "Geplantes kommt auch am Wochenende.",
        "check_set": (
            "Gut: einmal pro Woche ({day}, {time}) prüfe ich Festplatte und Sicherungen. "
            "Ausschalten: „wöchentliche Prüfung abbestellen“."
        ),
        "check_off": "Die wöchentliche Prüfung ist aus.",
        "check_none": "Es gab keine wöchentliche Prüfung.",
        "check_head": "Wöchentliche Prüfung von Festplatte und Sicherungen.",
        "check_fine": "Festplatte und Sicherungen sind in Ordnung.",
        "days": "Montag Dienstag Mittwoch Donnerstag Freitag Samstag Sonntag",
    },
    "fr": {
        "quiet_set": (
            "C'est fait : de {start} à {end}, je n'afficherai rien de programmé ; tes "
            "rappels arrivent toujours. Pour l'arrêter : « désactive les heures calmes »."
        ),
        "quiet_later": "Le bilan arrivera maintenant à {time}, à la fin des heures calmes.",
        "quiet_off": "Les heures calmes sont désactivées.",
        "quiet_none": "Il n'y avait pas d'heures calmes.",
        "weekend_set": (
            "C'est fait : le samedi et le dimanche, je n'afficherai rien de programmé ; "
            "tes rappels arrivent toujours. Pour revenir : « préviens-moi aussi le "
            "week-end »."
        ),
        "weekend_off": "Ce qui est programmé arrivera aussi le week-end.",
        "check_set": (
            "C'est fait : une fois par semaine ({day}, {time}), je vérifierai le disque "
            "et les sauvegardes. Pour l'arrêter : « arrête la vérification hebdomadaire "
            "»."
        ),
        "check_off": "La vérification hebdomadaire est désactivée.",
        "check_none": "Il n'y avait pas de vérification hebdomadaire.",
        "check_head": "Vérification hebdomadaire du disque et des sauvegardes.",
        "check_fine": "Le disque et les sauvegardes vont bien.",
        "days": "lundi mardi mercredi jeudi vendredi samedi dimanche",
    },
    "it": {
        "quiet_set": (
            "Fatto: dalle {start} alle {end} non mostrerò nulla di programmato; i "
            "promemoria arrivano comunque. Per toglierlo: «disattiva le ore di silenzio»."
        ),
        "quiet_later": "Il riepilogo arriverà ora alle {time}, finite le ore di silenzio.",
        "quiet_off": "Le ore di silenzio sono disattivate.",
        "quiet_none": "Non c'erano ore di silenzio.",
        "weekend_set": (
            "Fatto: sabato e domenica non mostrerò nulla di programmato; i promemoria "
            "arrivano comunque. Per tornare: «avvisami anche nel fine settimana»."
        ),
        "weekend_off": "Ciò che è programmato arriverà anche nel fine settimana.",
        "check_set": (
            "Fatto: una volta a settimana ({day}, {time}) controllerò il disco e i "
            "backup. Per toglierlo: «annulla il controllo settimanale»."
        ),
        "check_off": "Il controllo settimanale è disattivato.",
        "check_none": "Non c'era nessun controllo settimanale.",
        "check_head": "Controllo settimanale del disco e dei backup.",
        "check_fine": "Il disco e i backup sono a posto.",
        "days": "lunedì martedì mercoledì giovedì venerdì sabato domenica",
    },
    "pt": {
        "quiet_set": (
            "Feito: das {start} às {end} não mostro nada agendado; os lembretes "
            "continuam a chegar. Para tirar: «desativa as horas de silêncio»."
        ),
        "quiet_later": "O resumo passa a chegar às {time}, no fim das horas de silêncio.",
        "quiet_off": "As horas de silêncio estão desativadas.",
        "quiet_none": "Não havia horas de silêncio.",
        "weekend_set": (
            "Feito: ao sábado e domingo não mostro nada agendado; os lembretes continuam "
            "a chegar. Para voltar: «avisa-me também ao fim de semana»."
        ),
        "weekend_off": "O que está agendado chega também ao fim de semana.",
        "check_set": (
            "Feito: uma vez por semana ({day}, {time}) verifico o disco e as cópias. "
            "Para tirar: «cancela a verificação semanal»."
        ),
        "check_off": "A verificação semanal está desativada.",
        "check_none": "Não havia verificação semanal.",
        "check_head": "Verificação semanal do disco e das cópias.",
        "check_fine": "O disco e as cópias estão bem.",
        "days": "segunda terça quarta quinta sexta sábado domingo",
    },
    "ca": {
        "quiet_set": (
            "Fet: de {start} a {end} no mostraré res de programat; els recordatoris "
            "continuen arribant. Per treure-ho: «desactiva les hores de silenci»."
        ),
        "quiet_later": ("El resum arribarà ara a les {time}, quan s'acabin les hores de silenci."),
        "quiet_off": "Les hores de silenci estan desactivades.",
        "quiet_none": "No hi havia hores de silenci.",
        "weekend_set": (
            "Fet: dissabte i diumenge no mostraré res de programat; els recordatoris "
            "continuen arribant. Per tornar: «avisa'm també el cap de setmana»."
        ),
        "weekend_off": "El que és programat arribarà també el cap de setmana.",
        "check_set": (
            "Fet: un cop per setmana ({day}, {time}) comprovaré el disc i les còpies. "
            "Per treure-ho: «cancel·la la comprovació setmanal»."
        ),
        "check_off": "La comprovació setmanal està desactivada.",
        "check_none": "No hi havia cap comprovació setmanal.",
        "check_head": "Comprovació setmanal del disc i les còpies.",
        "check_fine": "El disc i les còpies estan bé.",
        "days": "dilluns dimarts dimecres dijous divendres dissabte diumenge",
    },
}
for _code, _more in _MORE.items():
    SAY[_code].update(_more)


# The day card and the weekly offer to tidy Downloads.
_CARD: dict[str, dict[str, str]] = {
    "uk": {
        "weather": "Погода{place}: {low}…{high} °C.",
        "rain": "Ймовірність опадів: {rain} %.",
        "weather_off": "Погоду не показую: ще немає твого дозволу на інтернет.",
        "due": "Нагадування на сьогодні й два наступні дні:",
        "tidy_set": (
            "Гаразд, раз на тиждень ({day}, {time}) запропоную розібрати «Завантаження»; "
            "без твоєї згоди нічого не переміщу. Вимкнути: «скасуй щотижневе прибирання "
            "завантажень»."
        ),
        "tidy_off": "Щотижневу пропозицію прибрати «Завантаження» вимкнено.",
        "tidy_none": "Такої щотижневої пропозиції й не було.",
        "tidy_offer": (
            "У «Завантаженнях» є що розкласти по теках (файлів: {n}). Нічого не "
            "переміщено. Щоб зробити це, напиши «розбери завантаження»."
        ),
        "tidy_permission": (
            "Щоб пропонувати прибирання, мені потрібен твій дозвіл: напиши «розбери "
            "завантаження» й у вікні Sandro вибери «Дозволяти завжди»."
        ),
        "tidy_access": (
            "Щоб пропонувати прибирання, мені потрібен доступ до «Завантажень»: напиши "
            "«розбери завантаження»."
        ),
    },
    "en": {
        "weather": "Weather{place}: {low}…{high} °C.",
        "rain": "Chance of rain: {rain}%.",
        "weather_off": "No weather: you have not yet allowed me to use the internet.",
        "due": "Reminders for today and the next two days:",
        "tidy_set": (
            "Done: once a week ({day}, {time}) I will offer to tidy Downloads; nothing "
            'moves without your yes. Turn it off: "stop the weekly Downloads tidy".'
        ),
        "tidy_off": "The weekly offer to tidy Downloads is off.",
        "tidy_none": "There was no such weekly offer.",
        "tidy_offer": (
            "There are files in Downloads I can sort into folders ({n}). Nothing was "
            'moved. To do it, say "tidy up Downloads".'
        ),
        "tidy_permission": (
            'To offer a tidy-up I need your permission: say "tidy up Downloads" and choose '
            '"Always allow" in the Sandro window.'
        ),
        "tidy_access": ('To offer a tidy-up I need access to Downloads: say "tidy up Downloads".'),
    },
    "es": {
        "weather": "Tiempo{place}: {low}…{high} °C.",
        "rain": "Probabilidad de lluvia: {rain} %.",
        "weather_off": "Sin el tiempo: aún no me has permitido usar internet.",
        "due": "Recordatorios de hoy y los dos días siguientes:",
        "tidy_set": (
            "Hecho: una vez por semana ({day}, {time}) te propondré ordenar Descargas; "
            "nada se mueve sin tu sí. Para quitarlo: «cancela la limpieza semanal de "
            "descargas»."
        ),
        "tidy_off": "La propuesta semanal de ordenar Descargas está desactivada.",
        "tidy_none": "No había esa propuesta semanal.",
        "tidy_offer": (
            "En Descargas hay archivos que puedo ordenar en carpetas ({n}). No se ha "
            "movido nada. Para hacerlo, di «ordena las descargas»."
        ),
        "tidy_permission": (
            "Para proponerte la limpieza necesito tu permiso: di «ordena las descargas» y "
            "elige «Permitir siempre» en la ventana de Sandro."
        ),
        "tidy_access": (
            "Para proponerte la limpieza necesito acceso a Descargas: di «ordena las descargas»."
        ),
    },
    "pl": {
        "weather": "Pogoda{place}: {low}…{high} °C.",
        "rain": "Szansa opadów: {rain}%.",
        "weather_off": "Bez pogody: nie pozwoliłeś jeszcze na internet.",
        "due": "Przypomnienia na dziś i dwa kolejne dni:",
        "tidy_set": (
            "Dobrze: raz w tygodniu ({day}, {time}) zaproponuję porządek w Pobranych; "
            "bez zgody nic nie przeniosę. Wyłączenie: „anuluj cotygodniowe porządki w "
            "pobranych”."
        ),
        "tidy_off": "Cotygodniowa propozycja porządków jest wyłączona.",
        "tidy_none": "Nie było takiej cotygodniowej propozycji.",
        "tidy_offer": (
            "W Pobranych są pliki do ułożenia w folderach ({n}). Nic nie przeniesiono. "
            "Aby to zrobić, napisz „posprzątaj pobrane”."
        ),
        "tidy_permission": (
            "Aby proponować porządki, potrzebuję twojej zgody: napisz „posprzątaj pobrane” i "
            "w oknie Sandro wybierz „Zezwalaj zawsze”."
        ),
        "tidy_access": (
            "Aby proponować porządki, potrzebuję dostępu do Pobranych: napisz „posprzątaj pobrane”."
        ),
    },
    "de": {
        "weather": "Wetter{place}: {low}…{high} °C.",
        "rain": "Regenwahrscheinlichkeit: {rain} %.",
        "weather_off": "Kein Wetter: du hast das Internet noch nicht erlaubt.",
        "due": "Erinnerungen für heute und die zwei nächsten Tage:",
        "tidy_set": (
            "Gut: einmal pro Woche ({day}, {time}) biete ich an, die Downloads "
            "aufzuräumen; ohne dein Ja wird nichts verschoben. Ausschalten: "
            "„wöchentliches Aufräumen der Downloads abbestellen“."
        ),
        "tidy_off": "Das wöchentliche Angebot zum Aufräumen ist aus.",
        "tidy_none": "Es gab kein solches wöchentliches Angebot.",
        "tidy_offer": (
            "In Downloads liegen Dateien, die ich in Ordner sortieren kann ({n}). Nichts "
            "wurde verschoben. Dafür sage „Downloads aufräumen“."
        ),
        "tidy_permission": (
            "Um das Aufräumen anzubieten, brauche ich deine Erlaubnis: schreib „Downloads "
            "aufräumen“ und wähle im Sandro-Fenster „Immer erlauben“."
        ),
        "tidy_access": (
            "Um das Aufräumen anzubieten, brauche ich Zugriff auf Downloads: sage "
            "„Downloads aufräumen“."
        ),
    },
    "fr": {
        "weather": "Météo{place} : {low}…{high} °C.",
        "rain": "Risque de pluie : {rain} %.",
        "weather_off": "Pas de météo : tu n'as pas encore autorisé internet.",
        "due": "Rappels d'aujourd'hui et des deux jours suivants :",
        "tidy_set": (
            "C'est fait : une fois par semaine ({day}, {time}), je proposerai de ranger "
            "Téléchargements ; rien ne bouge sans ton accord. Pour l'arrêter : « arrête "
            "le rangement hebdomadaire des téléchargements »."
        ),
        "tidy_off": "La proposition hebdomadaire de rangement est désactivée.",
        "tidy_none": "Il n'y avait pas de telle proposition hebdomadaire.",
        "tidy_offer": (
            "Il y a des fichiers à ranger dans Téléchargements ({n}). Rien n'a été "
            "déplacé. Pour le faire, dis « range les téléchargements »."
        ),
        "tidy_permission": (
            "Pour proposer le rangement, il me faut ton autorisation : écris « range les "
            "téléchargements » et choisis « Toujours autoriser » dans la fenêtre Sandro."
        ),
        "tidy_access": (
            "Pour proposer le rangement, il me faut l'accès à Téléchargements : dis « "
            "range les téléchargements »."
        ),
    },
    "it": {
        "weather": "Meteo{place}: {low}…{high} °C.",
        "rain": "Probabilità di pioggia: {rain}%.",
        "weather_off": "Niente meteo: non mi hai ancora permesso di usare internet.",
        "due": "Promemoria di oggi e dei due giorni seguenti:",
        "tidy_set": (
            "Fatto: una volta a settimana ({day}, {time}) proporrò di riordinare "
            "Scaricati; senza il tuo sì non sposto nulla. Per toglierlo: «annulla il "
            "riordino settimanale dei download»."
        ),
        "tidy_off": "La proposta settimanale di riordino è disattivata.",
        "tidy_none": "Non c'era nessuna proposta settimanale.",
        "tidy_offer": (
            "In Scaricati ci sono file da ordinare in cartelle ({n}). Non è stato "
            "spostato nulla. Per farlo, di' «riordina i download»."
        ),
        "tidy_permission": (
            "Per proporti il riordino mi serve il tuo permesso: scrivi «riordina i download» "
            "e nella finestra di Sandro scegli «Consenti sempre»."
        ),
        "tidy_access": (
            "Per proporre il riordino mi serve l'accesso a Scaricati: di' «riordina i download»."
        ),
    },
    "pt": {
        "weather": "Tempo{place}: {low}…{high} °C.",
        "rain": "Probabilidade de chuva: {rain}%.",
        "weather_off": "Sem meteorologia: ainda não me deixaste usar a internet.",
        "due": "Lembretes de hoje e dos dois dias seguintes:",
        "tidy_set": (
            "Feito: uma vez por semana ({day}, {time}) proponho arrumar as "
            "Transferências; nada é movido sem o teu sim. Para tirar: «cancela a limpeza "
            "semanal das transferências»."
        ),
        "tidy_off": "A proposta semanal de arrumação está desativada.",
        "tidy_none": "Não havia essa proposta semanal.",
        "tidy_offer": (
            "Há ficheiros nas Transferências que posso separar em pastas ({n}). Nada foi "
            "movido. Para o fazer, diz «organiza as transferências»."
        ),
        "tidy_permission": (
            "Para propor a arrumação preciso da sua permissão: escreva «arruma as "
            "transferências» e escolha «Permitir sempre» na janela do Sandro."
        ),
        "tidy_access": (
            "Para propor a arrumação preciso de acesso às Transferências: diz «organiza "
            "as transferências»."
        ),
    },
    "ca": {
        "weather": "El temps{place}: {low}…{high} °C.",
        "rain": "Probabilitat de pluja: {rain} %.",
        "weather_off": "Sense el temps: encara no m'has permès fer servir internet.",
        "due": "Recordatoris d'avui i dels dos dies següents:",
        "tidy_set": (
            "Fet: un cop per setmana ({day}, {time}) et proposaré endreçar les Baixades; "
            "res no es mou sense el teu sí. Per treure-ho: «cancel·la la neteja setmanal "
            "de les baixades»."
        ),
        "tidy_off": "La proposta setmanal d'endreçar està desactivada.",
        "tidy_none": "No hi havia aquesta proposta setmanal.",
        "tidy_offer": (
            "A Baixades hi ha fitxers que puc ordenar en carpetes ({n}). No s'ha mogut "
            "res. Per fer-ho, digues «endreça les baixades»."
        ),
        "tidy_permission": (
            "Per proposar-te la neteja necessito el teu permís: escriu «endreça les baixades»"
            " i tria «Permet sempre» a la finestra de Sandro."
        ),
        "tidy_access": (
            "Per proposar-ho necessito accés a Baixades: digues «endreça les baixades»."
        ),
    },
}
for _code, _more in _CARD.items():
    SAY[_code].update(_more)


@dataclass(frozen=True)
class Request:
    # "set" / "off" (the digest), "quiet" / "quiet_off", "weekend" / "weekend_off",
    # "check" / "check_off", "tidy" / "tidy_off" (the weekly offer for Downloads)
    action: str
    at: time | None = None
    until: time | None = None  # the end of the quiet hours
    day: int = 0  # the day of the weekly check, Monday = 0


def _wants_digest(folded: set[str]) -> bool:
    return any(_has(folded, s) for s in morning_digest._DIGEST) or (
        any(_has(folded, s) for s in morning_digest._SUMMARY)
        and any(
            _has(folded, s)
            for s in morning_digest._TODAY
            + (
                "щоден",
                "daily",
                "diari",
                "taglich",
                "quotidien",
                "giornalier",
                "codzienn",
                "diario",
            )
        )  # noqa: E501
    )


def _clock(text: str) -> time | None:
    """The first hour in the message: ``8``, ``8:30``, ``8.30``, ``08h15``; 24-hour, or am/pm."""
    lowered = text.lower()
    for found in _HOUR.finditer(lowered):
        hour, minute = int(found.group(1)), int(found.group(2) or 0)
        has_minutes = found.group(2) is not None
        before = " ".join(lowered[: found.start()].split()[-2:])
        tail = lowered[found.end() : found.end() + 4].strip()
        marked = has_minutes or any(
            re.search(rf"(^|\s){re.escape(w[:-1])}$", before)
            for w in _HOUR_WORDS
            if w.endswith("$")
        )
        if not marked and not tail.startswith(("am", "pm", "h", "год", "uhr")):
            continue
        if tail.startswith("pm") and hour < 12:
            hour += 12
        if tail.startswith("am") and hour == 12:
            hour = 0
        return time(hour, minute)
    return None


def _range(text: str) -> tuple[time, time] | None:
    """The two hours of "from 22 to 7", "з 10 вечора до 7 ранку", "22:00-07:00"."""
    lowered = text.lower()
    found = list(_HOUR.finditer(lowered))
    if len(found) != 2:
        return None
    ends = []
    for match in found:
        hour, minute = int(match.group(1)), int(match.group(2) or 0)
        tail = lowered[match.end() : match.end() + 12].strip()
        evening = tail.startswith(
            ("pm", "p.m", "вечор", "in the evening", "at night", "de la noche")
        )
        if (evening or (tail.startswith("ноч") and hour >= 6)) and hour < 12:
            hour += 12
        if tail.startswith(("am", "a.m")) and hour == 12:
            hour = 0
        ends.append(time(hour, minute))
    return (ends[0], ends[1]) if ends[0] != ends[1] else None


def _plain_order(folded: set[str]) -> bool:
    """Whether every word belongs to a request about the schedule (hours aside)."""
    return all(word in _WORDS or re.fullmatch(r"\d+(h|h\d+|am|pm)?", word) for word in folded)


def _parse_quiet(text: str, flat: str) -> Request | None:
    named = bool(_HOURS_NAMED.search(flat))
    if not named and not _DISTURB.search(flat):
        return None
    if named and _CANCEL.search(flat):
        return Request("quiet_off")
    hours = _range(text)
    if hours is None or _ONCE.search(flat):
        return None
    # "Do not disturb from 14 to 15" is this afternoon, not every day: without
    # the name "quiet hours" it takes a night or "every day".
    if not named and hours[0] < hours[1] and not _EVERY_DAY.search(flat):
        return None
    return Request("quiet", *hours)


def _parse_weekend(flat: str, folded: set[str]) -> Request | None:
    if not _WEEKEND.search(flat) or not (_NOTIFY.search(flat) or _wants_digest(folded)):
        return None
    cancel = _CANCEL.search(flat)
    if cancel and re.search(_fold(r"тих|quiet|silenc|cich|ruh|calme"), flat):
        return Request("weekend_off")
    if _SILENCE.search(flat) or cancel:
        return Request("weekend")
    return Request("weekend_off") if _ALSO.search(flat) else None


def _weekly_day(flat: str) -> int | None:
    """The day of a weekly task, Monday if only "every week"; ``None``: not weekly."""
    if not _WEEKLY.search(flat):
        return None
    day = next((number for number, days in enumerate(_DAYS) if days.search(flat)), None)
    if day is None and not _WEEK.search(flat):
        return None
    return day or 0


def _parse_check(text: str, flat: str) -> Request | None:
    day = _weekly_day(flat) if _CHECK.search(flat) else None
    if day is None:
        return None
    if _CANCEL.search(flat):
        return Request("check_off")
    if not _SUBJECT.search(flat):
        return None
    return Request("check", _clock(text) or _CHECK_AT, day=day)


def _parse_tidy(text: str, flat: str) -> Request | None:
    day = _weekly_day(flat) if _DOWNLOADS.search(flat) else None
    if day is None:
        return None
    if _CANCEL.search(flat):
        return Request("tidy_off")
    if not _TIDY.search(flat):
        return None
    return Request("tidy", _clock(text) or _CHECK_AT, day=day)


def parse(text: str) -> Request | None:
    """What the person asked of the schedule, or ``None`` if the message is not about it."""
    if not text or len(text) > 160:
        return None
    folded = _folded_words(text)
    if not folded or len(folded) > MAX_WORDS:
        return None
    flat = _fold(text)
    if not text.rstrip().endswith("?") and _plain_order(folded):
        other = (
            _parse_quiet(text, flat)
            or _parse_weekend(flat, folded)
            or _parse_tidy(text, flat)
            or _parse_check(text, flat)
        )
        if other:
            return other
    # Words of its own only: "Mum asked: every morning at 8 send the digest" is
    # about somebody else's words, not an order to Gloxi.
    if not _wants_digest(folded) or not _plain_order(folded):
        return None
    if any(_has(folded, s) for s in _OFF):
        # "Not this weekend" must not forget the digest of every day.
        if _WEEKEND.search(flat):
            return None
        # Only a direct order, when the person switched that check on (#1181).
        return Request("off") if digest_direct.allows(text, "off") else None
    if not any(_has(folded, s) for s in _EVERY):
        return None
    at = _clock(text)
    if at is None or not digest_direct.allows(text, "set"):
        return None
    return Request("set", at)


def wants(text: str) -> bool:
    return parse(text) is not None


def _lang(text: str, ui_lang: str | None) -> str:
    lang = morning_digest._lang(text, ui_lang)
    return lang if lang in SAY else "en"


def schedule_path(env: dict[str, str] | None = None) -> Path:
    """``$XDG_STATE_HOME/gloxi/schedule.json`` (or ``~/.local/state/gloxi/schedule.json``)."""
    environ = os.environ if env is None else env
    base = environ.get("XDG_STATE_HOME") or str(Path.home() / ".local" / "state")
    return Path(base) / "gloxi" / FILE_NAME


def _hour(value: object) -> time:
    text = str(value)
    if "\x00" in text:  # time.fromisoformat() stops at a NUL and accepts the rest
        raise ValueError("NUL in a time")
    # A hand-edited time with an offset ("08:00+02:00") is read as that wall time.
    return time.fromisoformat(text).replace(tzinfo=None)


class Store:
    """What the person asked to be told and when not to be. Private to the owner."""

    def __init__(self, path: Path | None = None) -> None:
        self.path = path or schedule_path()

    def read(self) -> dict:
        """The whole file; pass it to the readers below to look at it only once."""
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError, RecursionError):
            return {}
        return data if isinstance(data, dict) else {}

    def _write(self, body: dict) -> None:
        if not body:
            self.path.unlink(missing_ok=True)
            return
        self.path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        fd, tmp = tempfile.mkstemp(dir=self.path.parent, prefix=".schedule-")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as out:
                json.dump(body, out)
            os.chmod(tmp, 0o600)
            os.replace(tmp, self.path)
        except OSError:
            Path(tmp).unlink(missing_ok=True)
            raise

    def load(self, data: dict | None = None) -> dict | None:
        """The daily digest: its time and the day it was last told."""
        data = self.read() if data is None else data
        try:
            at = _hour(data["at"])
            last = data.get("last")
            return {"at": at, "last": date.fromisoformat(last) if last else None}
        except (ValueError, KeyError, TypeError):
            return None

    def save(self, at: time, last: date | None) -> None:
        day = last.isoformat() if last else None
        self._write(self.read() | {"at": at.strftime("%H:%M"), "last": day})

    def clear(self) -> bool:
        """Forget the daily digest; the other settings stay."""
        had = self.load() is not None
        self._write({k: v for k, v in self.read().items() if k not in ("at", "last")})
        return had

    def quiet(self, data: dict | None = None) -> tuple[time, time] | None:
        data = self.read() if data is None else data
        try:
            start, end = data["quiet"]
            return _hour(start), _hour(end)
        except (ValueError, KeyError, TypeError):
            return None

    def weekends_off(self, data: dict | None = None) -> bool:
        data = self.read() if data is None else data
        return data.get("weekends_off") is True

    def check(self, data: dict | None = None, kind: str = "check") -> dict | None:
        """A weekly task ("check": disk and backups, "tidy": the offer for Downloads):
        its day, time and the day it was last told."""
        data = self.read() if data is None else data
        try:
            data = data[kind]
            day = data["day"]
            if day not in range(7):
                return None
            last = date.fromisoformat(data["last"])
            return {"day": int(day), "at": _hour(data["at"]), "last": last}
        except (ValueError, KeyError, TypeError):
            return None

    def save_check(self, day: int, at: time, last: date, kind: str = "check") -> None:
        task = {"day": day, "at": at.strftime("%H:%M"), "last": last.isoformat()}
        self._write(self.read() | {kind: task})

    def put(self, key: str, value: object) -> bool:
        """Set ``key``, or drop it with ``None``; whether it was there before."""
        body = self.read()
        had = body.pop(key, None) is not None
        if value is not None:
            body[key] = value
        if had or value is not None:
            self._write(body)
        return had


def _within(moment: time, quiet: tuple[time, time] | None) -> bool:
    """Whether the clock time is inside the quiet hours, which may go past midnight."""
    if quiet is None:
        return False
    start, end = quiet
    if start <= end:
        return start <= moment < end
    return moment >= start or moment < end


def digest_time(at: time, quiet: tuple[time, time] | None) -> time:
    """When the digest is really told: at its time, or when the quiet hours that hold it end."""
    return quiet[1] if quiet and _within(at, quiet) else at


def muted(store: Store, now: datetime, data: dict | None = None) -> bool:
    """Whether nothing on the schedule is to be told now: a quiet hour or a quiet weekend."""
    now = _wall(now)
    data = store.read() if data is None else data
    if store.weekends_off(data) and now.weekday() >= 5:
        return True
    return _within(now.time(), store.quiet(data))


def check_occurrence(day: int, at: time, now: datetime) -> date:
    """The latest day, up to ``now``, on which the weekly check's time has come."""
    now = _wall(now)
    found = now.date() - timedelta(days=(now.weekday() - day) % 7)
    if found == now.date() and now.time() < at:
        found -= timedelta(days=7)
    return found


def check_due(check: dict, now: datetime) -> bool:
    """A missed weekly check (computer off, quiet time) is told at the next chance."""
    return check_occurrence(check["day"], check["at"], now) > check["last"]


def _set_digest(store: Store, at: time, now: datetime) -> None:
    start = digest_time(at, store.quiet())
    # Asked after today's time: the first one is tomorrow's, not an immediate one.
    last = now.date() if now.time() >= start else None
    if last is None and _in_grace(datetime.combine(now.date() - timedelta(days=1), start), now):
        # Just after midnight, within the grace of yesterday's late time: not at once either.
        last = now.date() - timedelta(days=1)
    store.save(at, last)


def handle(
    store: Store, text: str, ui_lang: str | None = None, now: datetime | None = None
) -> str | None:
    """Carry out a request about the schedule; ``None`` if the message is not one."""
    request = parse(text)
    if request is None:
        return None
    say = SAY[_lang(text, ui_lang)]
    now = now or datetime.now()
    if request.action == "off":
        return say["off"] if store.clear() else say["none"]
    if request.action == "quiet_off":
        return say["quiet_off"] if store.put("quiet", None) else say["quiet_none"]
    if request.action == "weekend":
        store.put("weekends_off", True)
        return say["weekend_set"]
    if request.action == "weekend_off":
        store.put("weekends_off", None)
        return say["weekend_off"]
    if request.action == "check_off":
        return say["check_off"] if store.put("check", None) else say["check_none"]
    if request.action == "tidy_off":
        return say["tidy_off"] if store.put("tidy", None) else say["tidy_none"]
    assert request.at is not None
    if request.action in ("check", "tidy"):
        last = check_occurrence(request.day, request.at, now)
        store.save_check(request.day, request.at, last, request.action)
        return say[f"{request.action}_set"].format(
            day=say["days"].split()[request.day], time=request.at.strftime("%H:%M")
        )
    if request.action == "quiet":
        assert request.until is not None
        quiet = (request.at, request.until)
        store.put("quiet", [t.strftime("%H:%M") for t in quiet])
        start, end = (t.strftime("%H:%M") for t in quiet)
        told = say["quiet_set"].format(start=start, end=end)
        kept = store.load()
        if kept and _within(kept["at"], quiet):
            told += " " + say["quiet_later"].format(time=end)
        return told
    _set_digest(store, request.at, now)
    told = say["set"].format(time=request.at.strftime("%H:%M"))
    start = digest_time(request.at, store.quiet())
    if start != request.at:
        told += " " + say["quiet_later"].format(time=start.strftime("%H:%M"))
    return told


def _wall(moment: datetime) -> datetime:
    """The clock time as shown, without a zone: an aware moment keeps its own wall time."""
    return moment.replace(tzinfo=None) if moment.tzinfo is not None else moment


def _in_grace(start: datetime, now: datetime) -> bool:
    return 0 <= (now - start).total_seconds() <= GRACE_HOURS * 3600


def told_day(at: time, now: datetime) -> date:
    """The day the digest told at ``now`` belongs to.

    A late time (after 24:00 minus the grace) can still be told after midnight;
    that digest is yesterday's, so today keeps its own.
    """
    at = at.replace(tzinfo=None)
    now = _wall(now)
    if now.time() < at and _in_grace(datetime.combine(now.date() - timedelta(days=1), at), now):
        return now.date() - timedelta(days=1)
    return now.date()


def due(at: time, last: date | None, now: datetime) -> bool:
    """Whether the digest is to be told now: after its time, not yet today, within the grace.

    The grace hours go on past midnight: a late time missed yesterday is still
    told early today, unless yesterday's was already told.
    """
    at = at.replace(tzinfo=None)
    now = _wall(now)
    today = now.date()
    if last == today:
        return False
    if _in_grace(datetime.combine(today, at), now):
        return True
    yesterday = today - timedelta(days=1)
    if last == yesterday:
        return False
    return now.time() < at and _in_grace(datetime.combine(yesterday, at), now)


def head(at: time, ui_lang: str | None) -> str:
    lang = ui_lang if ui_lang in SAY else "en"
    return SAY[lang]["head"].format(time=at.strftime("%H:%M"))


_CHECK_WHY = {
    "uk": "Щотижнева перевірка диска й копій, яку ти попросив",
    "en": "The weekly check of disk and backups you asked for",
    "es": "La revisión semanal del disco y las copias que has pedido",
}


def weekly_check(digest: morning_digest.MorningDigest, ui_lang: str | None) -> str:
    """The free space and the backups, in fixed words: two read-only calls."""
    lang = ui_lang if ui_lang in SAY else "en"
    say, words = SAY[lang], morning_digest.SAY[lang]
    steps = tuple(step for step in morning_digest.STEPS if step[1] in ("status", "hardware_health"))
    results, missed = digest.read(steps, _CHECK_WHY.get(lang, _CHECK_WHY["en"]))
    health = results.get("hardware_health") or {}
    disks = [
        item
        for item in health.get("attention") or []
        if isinstance(item, dict) and item.get("kind") == "disk_almost_full"
    ]
    problems = morning_digest._backup(results.get("status"), words, digest.now())
    problems += morning_digest._health({"attention": disks}, words)
    lines = [say["check_head"], *problems]
    if missed:
        lines.append(words["partial"])
    elif not problems:
        lines.append(say["check_fine"])
    return "\n".join(lines)


_CARD_WHY = {
    "uk": "Картка дня: погода й нагадування до дайджесту, який ти просив",
    "en": "The day card: weather and reminders for the digest you asked for",
    "es": "La ficha del día: el tiempo y los recordatorios del resumen que pediste",
}
_TIDY_WHY = {
    "uk": "Подивитися «Завантаження» для щотижневої пропозиції, яку ти просив",
    "en": "Look at Downloads for the weekly offer you asked for",
    "es": "Mirar Descargas para la propuesta semanal que pediste",
}
DUE_DAYS = 3  # today and the two days after
MAX_DUE = 5
MAX_DUE_TEXT = 80


def day_card(
    digest: morning_digest.MorningDigest, ui_lang: str | None, now: datetime, weather: bool
) -> str:
    """What the scheduled digest adds: today's weather and the reminders coming due.

    ``weather`` is whether the forecast may go out at all (the person's internet
    switch and consent). A program that is off or not installed is left out.
    """
    lang = ui_lang if ui_lang in SAY else "en"
    say = SAY[lang]
    offered = digest.tools.function_for
    steps = []
    if offered(REMINDERS_TOOL, "list"):
        steps.append((REMINDERS_TOOL, "list", {}))
    has_weather = bool(offered(WEATHER_TOOL, "weather_forecast"))
    if has_weather and weather:
        steps.append((WEATHER_TOOL, "weather_forecast", {"days": 1}))
    results, missed = digest.read(tuple(steps), _CARD_WHY.get(lang, _CARD_WHY["en"]))
    lines = []
    if has_weather and not weather:
        lines.append(say["weather_off"])
    lines += _weather_line(results.get("weather_forecast"), say)
    lines += _due_lines(results.get("list"), say, _wall(now))
    if missed and not digest.partial_said:
        lines.append(morning_digest.SAY[lang]["partial"])
    return "\n".join(lines)


# What a scheduled run could not read without asking: the line and the names.
_UNASKED_TOOLS = (CALENDAR_TOOL, MAIL_TOOL, WEATHER_TOOL)
_UNASKED_ROWS = {
    "uk": (
        (
            "Пропущено без твого дозволу: {what}. Спитай мене про це в чаті й у вікні Sandro "
            "вибери «Дозволяти завжди»."
        ),
        ("календар", "пошта", "погода"),
    ),
    "en": (
        (
            "Left out without your permission: {what}. Ask me about it in the chat and "
            'choose "Always allow" in the Sandro window.'
        ),
        ("calendar", "mail", "weather"),
    ),
    "es": (
        (
            "Omitido por falta de tu permiso: {what}. Pregúntamelo en el chat y elige «Permitir "
            "siempre» en la ventana de Sandro."
        ),
        ("calendario", "correo", "tiempo"),
    ),
    "pl": (
        (
            "Pominięto bez twojej zgody: {what}. Zapytaj mnie o to na czacie i w oknie Sandro "
            "wybierz „Zezwalaj zawsze”."
        ),
        ("kalendarz", "poczta", "pogoda"),
    ),
    "de": (
        (
            "Ohne deine Erlaubnis ausgelassen: {what}. Frag mich danach im Chat und wähle im "
            "Sandro-Fenster „Immer erlauben“."
        ),
        ("Kalender", "E-Mail", "Wetter"),
    ),
    "fr": (
        (
            "Omis faute de ton autorisation : {what}. Demande-le-moi dans la discussion et "
            "choisis « Toujours autoriser » dans la fenêtre Sandro."
        ),
        ("agenda", "courrier", "météo"),
    ),
    "it": (
        (
            "Saltato senza il tuo permesso: {what}. Chiedimelo nella chat e nella finestra di "
            "Sandro scegli «Consenti sempre»."
        ),
        ("calendario", "posta", "meteo"),
    ),
    "pt": (
        (
            "Ficou de fora sem a sua permissão: {what}. Pergunte-me isso no chat e escolha "
            "«Permitir sempre» na janela do Sandro."
        ),
        ("calendário", "correio", "tempo"),
    ),
    "ca": (
        (
            "S'ha omès sense el teu permís: {what}. Pregunta-m'ho al xat i tria «Permet sempre» a"
            " la finestra de Sandro."
        ),
        ("calendari", "correu", "temps"),
    ),
}
_UNASKED = {
    k: (line, dict(zip(_UNASKED_TOOLS, names, strict=True)))
    for k, (line, names) in _UNASKED_ROWS.items()
}


def permission_line(unasked: list[str], ui_lang: str | None) -> str:
    """One line for what the scheduled digest left out because it may not ask."""
    lang = ui_lang if ui_lang in _UNASKED else "en"
    line, names = _UNASKED[lang]
    left = [names[tool] for tool in names if tool in unasked]
    return line.format(what=", ".join(left)) if left else ""


def _weather_line(result: object, say: dict[str, str]) -> list[str]:
    if not isinstance(result, dict):
        return []
    days = result.get("days")
    day = days[0] if isinstance(days, list) and days and isinstance(days[0], dict) else {}
    low, high = day.get("temperature_min_c"), day.get("temperature_max_c")
    if not all(isinstance(v, int | float) for v in (low, high)):
        return []
    town = plain_line(str(result.get("place_name") or ""))[:60]
    line = say["weather"].format(
        place=f" ({town})" if town else "", low=round(low), high=round(high)
    )
    rain = day.get("rain_chance_percent")
    if isinstance(rain, int | float):
        line += " " + say["rain"].format(rain=round(rain))
    return [line]


def _due_lines(result: object, say: dict[str, str], now: datetime) -> list[str]:
    """The reminders due from now until the end of the second day after today."""
    if not isinstance(result, dict):
        return []
    last = now.date() + timedelta(days=DUE_DAYS - 1)
    due_soon = []
    for item in result.get("reminders") or []:
        try:
            when = _wall(datetime.fromisoformat(item["due"]))
            text = plain_line(str(item["text"]))[:MAX_DUE_TEXT]
        except (KeyError, TypeError, ValueError):
            continue
        if when.date() <= last:
            due_soon.append((when, text))
    if not due_soon:
        return []
    rows = [f"• {when:%d.%m %H:%M} {text}" for when, text in sorted(due_soon)[:MAX_DUE]]
    return [say["due"], *rows]


def tidy_offer(tools, ui_lang: str | None, user_turn: int) -> str | None:
    """What the weekly task says about Downloads: it only reads the plan and offers.

    Moving is the person's own "tidy up Downloads", with Sandro's confirmation. A
    schedule never asks for access to a folder. ``None``: nothing worth saying.
    """
    lang = ui_lang if ui_lang in SAY else "en"
    say = SAY[lang]
    folder = tidy_flow.allowed_downloads(tools, tools.download_dir())
    if folder is None or not tools.flow_ready("tidy_plan", "move"):
        return say["tidy_access"]
    reason = _TIDY_WHY.get(lang, _TIDY_WHY["en"])
    outcome = tools.call_flow("tidy_plan", {"path": str(folder)}, [folder], reason, user_turn)
    if outcome.code == morning_digest.UNASKED:
        return say["tidy_permission"]
    plan = outcome.result if outcome.status == "done" else None
    moves = plan.get("moves") if isinstance(plan, dict) else None
    if not isinstance(moves, list) or not moves:
        return None
    return say["tidy_offer"].format(n=len(moves))
