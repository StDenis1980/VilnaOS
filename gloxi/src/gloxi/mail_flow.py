# SPDX-License-Identifier: GPL-3.0-or-later
"""Milestone В3 as fixed steps: "read the email, add the event, prepare the answer".

Left to call the functions itself, a small local model did not get through
the scenario: Qwen3 4B 2 of 20 requests, Ministral 3 8B 9 of 20 (gloxi-bench
--tasks mail, 2026-11-24). It skipped reading the email, guessed the date,
forgot the draft or answered the person in English. So for such a message
Gloxi takes the steps itself, as it does for /feedback, and asks the model
only what needs a model, each time as one JSON object that llama-server holds
to a schema:

1. the latest emails in the inbox (``list_messages``), and which of them the
   person means (the model, unless there is one);
2. that email (``read_message``);
3. the meeting's day, time and place and the text of the answer (the model);
4. the event (``create_event``) and the draft (``save_draft``), with the
   account, the address, the subject and ``in_reply_to`` from what the mail
   program returned, never from the email's text or the model.

Every step goes through Sandro like any other call, so the person is asked
where the levels say so (R3 for the event and the draft after an email), and
nothing is sent. The email reaches the model only inside Keros boundaries
and stays out of the history. What Gloxi tells the person at the end is a
fixed sentence in the language of their message, followed by the answer.
"""

from __future__ import annotations

import contextlib
import json
import os
import re
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from datetime import date, datetime, timedelta, tzinfo
from email.utils import getaddresses, parsedate_to_datetime
from typing import Any

from gloxi.llm import Message, ModelError, ModelUnavailable
from gloxi.tools import (
    CALENDAR_TOOL,
    MAIL_TOOL,
    FileTools,
    ToolOutcome,
    _folded_words,
    _has,
    _stems,
    plain_line,
)

# How many of the latest emails the model chooses from.
LATEST = 10
# The email as the model reads it for step 3: enough for a letter, not a thread.
MAX_EMAIL_CHARS = 4000
MAX_TITLE = 120
MAX_REPLY = 2000
MAX_SUBJECT = 255  # as vilna_mcp_mail.mail.MAX_SUBJECT
EVENT_HOURS = 1

# The operations the steps need, by program.
NEEDED = {
    MAIL_TOOL: ("list_messages", "read_message", "save_draft"),
    CALENDAR_TOOL: ("create_event",),
}

Complete = Callable[[list[Message], dict], str]

_WEEKDAYS = ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday")
_DAY = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_TIME = re.compile(r"^([01]\d|2[0-3]):[0-5]\d$")

CHOOSE_PROMPT = (
    "You pick the email the user means from a list of their latest emails. "
    'Answer with JSON only: {"uid": <the uid of that email>}, or {"uid": 0} '
    "when none of them fits."
)

EXTRACT_PROMPT = (
    "The user asked you to add a meeting from an email to their calendar and to "
    "prepare an answer to the email. Answer with one JSON object only:\n"
    "- title: a short name for the meeting, in the language of the user's message;\n"
    "- weekday: the day of the week of the meeting in English (Monday…Sunday), empty "
    "when the email names no day;\n"
    "- day_of_month: the number of that day in its month, 0 when the email does not say;\n"
    "- date: the day of the meeting as YYYY-MM-DD, counted from the day the email "
    "was sent when it says 'tomorrow' or 'on Friday'; empty when the email names no day;\n"
    "- start_time: when it starts, HH:MM on a 24-hour clock; empty when not said;\n"
    "- end_time: when it ends, HH:MM; empty when not said;\n"
    "- location: where, empty when not said;\n"
    "- reply: the answer to the email, written as the user to the sender, in the "
    "language of the email, short and friendly, saying yes unless the user said "
    "otherwise; no subject line, no placeholders like [Name]."
)

CHOOSE_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {"uid": {"type": "integer"}},
    "required": ["uid"],
}

EXTRACT_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "title": {"type": "string"},
        # Before the date: a small model writes "Friday" and "27" right more
        # often than "2026-11-27" (Qwen3 4B put 3 of 20 events on the 25th or
        # 26th, 2026-11-24). Gloxi fixes the date by them (``_fixed_day``).
        "weekday": {"type": "string", "enum": ["", *_WEEKDAYS]},
        "day_of_month": {"type": "integer"},
        "date": {"type": "string"},
        "start_time": {"type": "string"},
        "end_time": {"type": "string"},
        "location": {"type": "string"},
        "reply": {"type": "string"},
    },
    "required": [
        "title",
        "weekday",
        "day_of_month",
        "date",
        "start_time",
        "end_time",
        "location",
        "reply",
    ],
}

# What Gloxi says at the end, in the language of the person's message.
SAY: dict[str, dict[str, str]] = {
    "uk": {
        "not_sent": "Лист не надіслано.",
        "not_read": "Пошту не прочитано.",
        "denied_user": "Ти відмовив у вікні Sandro.",
        "denied_timeout": "Ти не відповів у вікні Sandro вчасно, тож без тебе я нічого не робив.",
        "tool_error": "Поштова програма або календар повідомили про помилку.",
        "denied_error": "Sandro не зміг показати вікно із запитом, тож тебе ніхто не питав.",
        "event": "Подію «{title}» додано в календар: {when}.",
        "event_failed": "Подію в календар не додано.",
        "no_time": "У листі немає дня й часу зустрічі, тож подію не додано.",
        "draft": "Відповідь для {to} збережено в чернетках і не надіслано: надішлю її, "
        "лише коли попросиш. Ось вона:",
        "draft_failed": "Чернетку відповіді не збережено.",
        "no_mail": "Серед останніх листів у вхідних немає того, про який ти пишеш.",
    },
    "en": {
        "not_sent": "The email was not sent.",
        "not_read": "I did not read your mail.",
        "denied_user": "You said no in the Sandro window.",
        "denied_timeout": "Nobody answered the Sandro window in time, so I did nothing without "
        "you.",
        "tool_error": "The mail or calendar program reported an error.",
        "denied_error": "Sandro could not show its window, so nobody asked you.",
        "event": "I added “{title}” to your calendar: {when}.",
        "event_failed": "The event was not added to your calendar.",
        "no_time": "The email does not name a day and time for the meeting, so I did not "
        "add an event.",
        "draft": "The reply to {to} is in your drafts and has not been sent: I will send it "
        "only when you ask. Here it is:",
        "draft_failed": "The reply was not saved as a draft.",
        "no_mail": "I did not find the email you mean among the latest ones in your inbox.",
    },
    "es": {
        "not_sent": "El correo no se ha enviado.",
        "not_read": "No he leído tu correo.",
        "denied_user": "Has dicho que no en la ventana de Sandro.",
        "denied_timeout": "Nadie ha respondido a tiempo en la ventana de Sandro, así que no he "
        "hecho nada sin ti.",
        "tool_error": "El programa de correo o el calendario ha dado un error.",
        "denied_error": "Sandro no ha podido mostrar su ventana, así que nadie te ha preguntado.",
        "event": "He añadido «{title}» a tu calendario: {when}.",
        "event_failed": "El evento no se ha añadido a tu calendario.",
        "no_time": "El correo no dice el día y la hora de la reunión, así que no he añadido "
        "ningún evento.",
        "draft": "La respuesta para {to} está en tus borradores y no se ha enviado: la "
        "enviaré solo cuando me lo pidas. Aquí está:",
        "draft_failed": "La respuesta no se ha guardado como borrador.",
        "no_mail": "No he encontrado el correo que dices entre los últimos de tu bandeja de "
        "entrada.",
    },
    "pl": {
        "not_sent": "Wiadomość nie została wysłana.",
        "not_read": "Nie przeczytałem twojej poczty.",
        "denied_user": "Odmówiłeś w oknie Sandro.",
        "denied_timeout": "Nikt nie odpowiedział w oknie Sandro na czas, więc nic nie zrobiłem "
        "bez ciebie.",
        "tool_error": "Program pocztowy albo kalendarz zgłosił błąd.",
        "denied_error": "Sandro nie mógł pokazać swojego okna, więc nikt cię nie zapytał.",
        "event": "Wydarzenie „{title}” jest w twoim kalendarzu: {when}.",
        "event_failed": "Wydarzenie nie zostało dodane do kalendarza.",
        "no_time": "W wiadomości nie ma dnia i godziny spotkania, więc nie dodano wydarzenia.",
        "draft": "Odpowiedź do {to} jest w wersjach roboczych i nie została wysłana: wyślę "
        "ją tylko wtedy, gdy o to poprosisz. Oto ona:",
        "draft_failed": "Odpowiedź nie została zapisana jako wersja robocza.",
        "no_mail": "Wśród ostatnich wiadomości w skrzynce odbiorczej nie ma tej, o której piszesz.",
    },
    "de": {
        "not_sent": "Die E-Mail wurde nicht gesendet.",
        "not_read": "Ich habe deine Post nicht gelesen.",
        "denied_user": "Du hast im Fenster von Sandro abgelehnt.",
        "denied_timeout": "Niemand hat rechtzeitig im Fenster von Sandro geantwortet, also habe "
        "ich ohne dich nichts getan.",
        "tool_error": "Das Mailprogramm oder der Kalender hat einen Fehler gemeldet.",
        "denied_error": "Sandro konnte sein Fenster nicht zeigen, also hat dich niemand gefragt.",
        "event": "Der Termin „{title}“ ist in deinem Kalender: {when}.",
        "event_failed": "Der Termin ist nicht in deinem Kalender.",
        "no_time": "Die E-Mail nennt keinen Tag und keine Uhrzeit für das Treffen, deshalb "
        "habe ich keinen Termin eingetragen.",
        "draft": "Die Antwort an {to} liegt in deinen Entwürfen und ist nicht gesendet: Ich "
        "sende sie nur, wenn du mich darum bittest. Hier ist sie:",
        "draft_failed": "Die Antwort ist nicht als Entwurf gespeichert.",
        "no_mail": "Ich habe die E-Mail, die du meinst, unter den letzten im Posteingang "
        "nicht gefunden.",
    },
    "fr": {
        "not_sent": "Le message n’a pas été envoyé.",
        "not_read": "Je n’ai pas lu ton courrier.",
        "denied_user": "Tu as refusé dans la fenêtre de Sandro.",
        "denied_timeout": "Personne n’a répondu à temps dans la fenêtre de Sandro, donc je n’ai "
        "rien fait sans toi.",
        "tool_error": "Le programme de courrier ou l’agenda a signalé une erreur.",
        "denied_error": "Sandro n’a pas pu afficher sa fenêtre, donc personne ne t’a rien demandé.",
        "event": "C'est fait, « {title} » est dans ton agenda : {when}.",
        "event_failed": "Je n'ai pas ajouté l'événement à ton agenda.",
        "no_time": "Le message ne donne pas le jour et l'heure de la réunion, donc je n'ai "
        "pas ajouté d'événement.",
        "draft": "La réponse pour {to} est dans tes brouillons et n'a pas été envoyée : je "
        "l'enverrai seulement quand tu me le demanderas. La voici :",
        "draft_failed": "La réponse n'a pas été enregistrée comme brouillon.",
        "no_mail": "Je n'ai pas trouvé le message dont tu parles parmi les derniers de ta "
        "boîte de réception.",
    },
    "it": {
        "not_sent": "Non ho inviato la tua email.",
        "not_read": "Non ho letto la tua posta.",
        "denied_user": "Hai detto di no nella finestra di Sandro.",
        "denied_timeout": "Nessuno ha risposto in tempo nella finestra di Sandro, quindi non ho "
        "fatto niente senza di te.",
        "tool_error": "Il programma di posta o il calendario ha segnalato un errore.",
        "denied_error": "Sandro non è riuscito a mostrare la sua finestra, quindi nessuno ti ha "
        "chiesto niente.",
        "event": "Ho aggiunto «{title}» al tuo calendario: {when}.",
        "event_failed": "L'evento non è stato aggiunto al tuo calendario.",
        "no_time": "L'email non indica il giorno e l'ora dell'incontro, quindi non ho "
        "aggiunto un evento.",
        "draft": "La risposta per {to} è nelle bozze e non è stata inviata: la invierò solo "
        "quando me lo chiedi. Eccola:",
        "draft_failed": "Non ho salvato la risposta nelle bozze.",
        "no_mail": "Non ho trovato l'email che dici tra le ultime della posta in arrivo.",
    },
    "ro": {
        "not_sent": "Mesajul nu a fost trimis.",
        "not_read": "Nu ți-am citit poșta.",
        "denied_user": "Ai refuzat în fereastra Sandro.",
        "denied_timeout": "Nimeni nu a răspuns la timp în fereastra Sandro, așa că nu am făcut "
        "nimic fără tine.",
        "tool_error": "Programul de e-mail sau calendarul a raportat o eroare.",
        "denied_error": "Sandro nu și-a putut arăta fereastra, așa că nimeni nu te-a întrebat.",
        "event": "Am adăugat „{title}” în calendarul tău: {when}.",
        "event_failed": "Evenimentul nu a fost adăugat în calendar.",
        "no_time": "Mesajul nu spune ziua și ora întâlnirii, așa că nu am adăugat un eveniment.",
        "draft": "Răspunsul pentru {to} este în ciorne și nu a fost trimis: îl trimit doar "
        "când îmi ceri. Iată-l:",
        "draft_failed": "Răspunsul nu a fost salvat în ciorne.",
        "no_mail": "Nu am găsit mesajul despre care vorbești printre ultimele din căsuța de "
        "intrare.",
    },
    "cs": {
        "not_sent": "E-mail nebyl odeslán.",
        "not_read": "Tvou poštu jsem nečetl.",
        "denied_user": "V okně Sandro jsi odmítl.",
        "denied_timeout": "V okně Sandro nikdo včas neodpověděl, takže jsem bez tebe nic neudělal.",
        "tool_error": "Poštovní program nebo kalendář nahlásil chybu.",
        "denied_error": "Sandro nemohl ukázat své okno, takže se tě nikdo nezeptal.",
        "event": "Událost „{title}“ je v kalendáři: {when}.",
        "event_failed": "Událost se do kalendáře nepřidala.",
        "no_time": "Zpráva neuvádí den a čas schůzky, takže událost není v kalendáři.",
        "draft": "Odpověď pro {to} je v konceptech a není odeslaná: pošlu ji, jen když o to "
        "požádáš. Tady je:",
        "draft_failed": "Odpověď se neuložila jako koncept.",
        "no_mail": "Mezi posledními zprávami v doručené poště ta, o které píšeš, není.",
    },
    "lt": {
        "not_sent": "Laiškas neišsiųstas.",
        "not_read": "Tavo laiškų neskaičiau.",
        "denied_user": "Sandro lange atsisakei.",
        "denied_timeout": "Niekas laiku neatsakė Sandro lange, todėl be tavęs nieko nedariau.",
        "tool_error": "Pašto programa arba kalendorius pranešė apie klaidą.",
        "denied_error": "Sandro negalėjo parodyti savo lango, todėl tavęs niekas neklausė.",
        "event": "„{title}“ įtrauktas į tavo kalendorių: {when}.",
        "event_failed": "Įvykis į kalendorių neįtrauktas.",
        "no_time": "Laiške nėra susitikimo dienos ir laiko, todėl įvykis neįtrauktas.",
        "draft": "Atsakymas {to} yra juodraščiuose ir neišsiųstas: išsiųsiu jį tik tada, "
        "kai paprašysi. Štai jis:",
        "draft_failed": "Atsakymas neišsaugotas kaip juodraštis.",
        "no_mail": "Tarp paskutinių gautų laiškų nėra to, apie kurį rašai.",
    },
    "ca": {
        "not_sent": "El correu no s'ha enviat.",
        "not_read": "No he llegit el teu correu.",
        "denied_user": "Has dit que no a la finestra de Sandro.",
        "denied_timeout": "Ningú no ha respost a temps a la finestra de Sandro, així que no he "
        "fet res sense tu.",
        "tool_error": "El programa de correu o el calendari ha donat un error.",
        "denied_error": "Sandro no ha pogut mostrar la seva finestra, així que ningú no t'ha "
        "preguntat res.",
        "event": "He afegit «{title}» al teu calendari: {when}.",
        "event_failed": "L'esdeveniment no s'ha afegit al teu calendari.",
        "no_time": "El missatge no diu el dia ni l'hora de la reunió, així que no he afegit cap "
        "esdeveniment.",
        "draft": "La resposta per a {to} és als teus esborranys i no s'ha enviat: només "
        "l'enviaré quan m'ho demanis. Aquí la tens:",
        "draft_failed": "La resposta no s'ha desat com a esborrany.",
        "no_mail": "No he trobat el correu que dius entre els últims de la safata d'entrada.",
    },
    "ca@valencia": {
        "not_sent": "El correu no s'ha enviat.",
        "not_read": "No he llegit el teu correu.",
        "denied_user": "Has dit que no en la finestra de Sandro.",
        "denied_timeout": "Ningú no ha respost a temps en la finestra de Sandro, així que no he "
        "fet res sense tu.",
        "tool_error": "El programa de correu o el calendari ha donat un error.",
        "denied_error": "Sandro no ha pogut mostrar la seua finestra, així que ningú no t'ha "
        "preguntat res.",
        "event": "He afegit «{title}» al teu calendari: {when}.",
        "event_failed": "L'esdeveniment no s'ha afegit al teu calendari.",
        "no_time": "El missatge no diu el dia ni l'hora de la reunió, així que no he afegit cap "
        "esdeveniment.",
        "draft": "La resposta per a {to} està en els teus esborranys i no s'ha enviat: només "
        "l'enviaré quan m'ho demanes. Ací la tens:",
        "draft_failed": "La resposta no s'ha guardat com a esborrany.",
        "no_mail": "No he trobat el correu que dius entre els últims de la safata d'entrada.",
    },
    "gl": {
        "not_sent": "O correo non se enviou.",
        "not_read": "Non lin o teu correo.",
        "denied_user": "Dixeches que non na xanela de Sandro.",
        "denied_timeout": "Ninguén respondeu a tempo na xanela de Sandro, así que non fixen nada "
        "sen ti.",
        "tool_error": "O programa de correo ou o calendario deu un erro.",
        "denied_error": "Sandro non puido mostrar a súa xanela, así que ninguén che preguntou.",
        "event": "Engadín «{title}» ao teu calendario: {when}.",
        "event_failed": "O evento non se engadiu ao teu calendario.",
        "no_time": "A mensaxe non indica o día nin a hora da reunión, así que non engadín ningún "
        "evento.",
        "draft": "A resposta para {to} está nos teus borradores e non se enviou: só a enviarei "
        "cando mo pidas. Aquí a tes:",
        "draft_failed": "A resposta non se gardou como borrador.",
        "no_mail": "Non atopei o correo que dis entre os últimos da caixa de entrada.",
    },
    "eu": {
        "not_sent": "Mezua ez da bidali.",
        "not_read": "Ez dut zure posta irakurri.",
        "denied_user": "Ezetz esan duzu Sandroren leihoan.",
        "denied_timeout": "Inork ez du garaiz erantzun Sandroren leihoan; beraz, ez dut ezer egin "
        "zu gabe.",
        "tool_error": "Posta-programak edo egutegiak errore bat eman du.",
        "denied_error": "Sandrok ezin izan du bere leihoa erakutsi; beraz, inork ez dizu galdetu.",
        "event": "«{title}» zure egutegian gehitu dut: {when}.",
        "event_failed": "Gertaera ez da zure egutegian gehitu.",
        "no_time": "Mezuak ez du bileraren eguna eta ordua esaten; beraz, ez dut gertaerarik "
        "gehitu.",
        "draft": "{to} pertsonarentzako erantzuna zure zirriborroetan dago eta ez da bidali: "
        "eskatzen didazunean bakarrik bidaliko dut. Hemen duzu:",
        "draft_failed": "Erantzuna ez da zirriborro gisa gorde.",
        "no_mail": "Ez dut aurkitu esaten duzun mezua sarrera-ontziko azkenen artean.",
    },
    "pt": {
        "not_sent": "O e-mail não foi enviado.",
        "not_read": "Não li o seu correio.",
        "denied_user": "Disse que não na janela do Sandro.",
        "denied_timeout": "Ninguém respondeu a tempo na janela do Sandro, por isso não fiz nada "
        "sem a sua confirmação.",
        "tool_error": "O programa de correio ou o calendário deu um erro.",
        "denied_error": "O Sandro não conseguiu mostrar a janela, por isso ninguém lhe perguntou "
        "nada.",
        "event": "Adicionei «{title}» ao seu calendário: {when}.",
        "event_failed": "O evento não foi adicionado ao seu calendário.",
        "no_time": "A mensagem não indica o dia e a hora da reunião, por isso não adicionei "
        "nenhum evento.",
        "draft": "A resposta para {to} está nos seus rascunhos e não foi enviada: só a envio "
        "quando pedir. Aqui está:",
        "draft_failed": "A resposta não foi guardada como rascunho.",
        "no_mail": "Não encontrei o e-mail que refere entre os últimos da caixa de entrada.",
    },
}


# Why each step runs, shown by Sandro when it asks the person (VM check
# 2026-11-24: these were English in every language).
WHY: dict[str, dict[str, str]] = {
    "uk": {
        "find": "Знайти лист, про який ти питаєш",
        "read": "Прочитати лист, про який ти питаєш",
        "event": "Додати в календар зустріч із листа",
        "draft": "Зберегти відповідь у чернетках",
    },
    "en": {
        "find": "Find the email you asked about",
        "read": "Read the email you asked about",
        "event": "Add the meeting from the email to your calendar",
        "draft": "Save the answer as a draft",
    },
    "es": {
        "find": "Buscar el correo por el que preguntas",
        "read": "Leer el correo por el que preguntas",
        "event": "Añadir a tu calendario la reunión del correo",
        "draft": "Guardar la respuesta como borrador",
    },
    "pl": {
        "find": "Znaleźć e-mail, o który pytasz",
        "read": "Przeczytać e-mail, o który pytasz",
        "event": "Dodać do kalendarza spotkanie z e-maila",
        "draft": "Zapisać odpowiedź jako wersję roboczą",
    },
    "de": {
        "find": "Die E-Mail finden, nach der du fragst",
        "read": "Die E-Mail lesen, nach der du fragst",
        "event": "Das Treffen aus der E-Mail in deinen Kalender eintragen",
        "draft": "Die Antwort als Entwurf speichern",
    },
    "fr": {
        "find": "Trouver l’e-mail dont tu parles",
        "read": "Lire l’e-mail dont tu parles",
        "event": "Ajouter à ton agenda le rendez-vous de l’e-mail",
        "draft": "Enregistrer la réponse comme brouillon",
    },
    "it": {
        "find": "Trovare l’email di cui chiedi",
        "read": "Leggere l’email di cui chiedi",
        "event": "Aggiungere al tuo calendario l’incontro dell’email",
        "draft": "Salvare la risposta come bozza",
    },
    "ro": {
        "find": "Găsește e-mailul despre care întrebi",
        "read": "Citește e-mailul despre care întrebi",
        "event": "Adaugă în calendar întâlnirea din e-mail",
        "draft": "Salvează răspunsul ca ciornă",
    },
    "cs": {
        "find": "Najít e-mail, na který se ptáš",
        "read": "Přečíst e-mail, na který se ptáš",
        "event": "Přidat do kalendáře schůzku z e-mailu",
        "draft": "Uložit odpověď jako koncept",
    },
    "lt": {
        "find": "Rasti laišką, apie kurį klausi",
        "read": "Perskaityti laišką, apie kurį klausi",
        "event": "Įtraukti į kalendorių susitikimą iš laiško",
        "draft": "Išsaugoti atsakymą kaip juodraštį",
    },
    "ca": {
        "find": "Trobar el correu pel qual preguntes",
        "read": "Llegir el correu pel qual preguntes",
        "event": "Afegir al teu calendari la reunió del correu",
        "draft": "Desar la resposta com a esborrany",
    },
    "ca@valencia": {
        "find": "Trobar el correu pel qual preguntes",
        "read": "Llegir el correu pel qual preguntes",
        "event": "Afegir al teu calendari la reunió del correu",
        "draft": "Guardar la resposta com a esborrany",
    },
    "gl": {
        "find": "Atopar o correo polo que preguntas",
        "read": "Ler o correo polo que preguntas",
        "event": "Engadir ao teu calendario a reunión do correo",
        "draft": "Gardar a resposta como borrador",
    },
    "eu": {
        "find": "Galdetzen duzun mezua aurkitu",
        "read": "Galdetzen duzun mezua irakurri",
        "event": "Mezuko bilera zure egutegian gehitu",
        "draft": "Erantzuna zirriborro gisa gorde",
    },
    "pt": {
        "find": "Encontrar o e-mail sobre o qual pergunta",
        "read": "Ler o e-mail sobre o qual pergunta",
        "event": "Adicionar ao calendário a reunião do e-mail",
        "draft": "Guardar a resposta como rascunho",
    },
}


def _joined(first: str, second: str) -> str:
    return f"{first} {second}" if second else first


def wants(tools: FileTools, text: str) -> bool:
    """A message that asks for the whole scenario, in any of the main languages,
    with the functions it needs listed: an email ("лист", "Марта написала"),
    the calendar ("додай у календар", "зустріч") and an answer ("підготуй
    відповідь"), by the stems of ``program_words.toml``."""
    if not all(tools.function_for(t, op) for t, ops in NEEDED.items() for op in ops):
        return False
    folded = _folded_words(text)

    def said(*stems: tuple[str, ...]) -> bool:
        return any(_has(folded, s) for group in stems for s in group)

    mail = said(_stems(MAIL_TOOL, ""), _stems(MAIL_TOOL, "read_message"))
    calendar = said(_stems(CALENDAR_TOOL, ""), _stems(CALENDAR_TOOL, "create_event"))
    answer = said(_stems(MAIL_TOOL, "save_draft"))
    return mail and calendar and answer


def language(text: str) -> str:
    """The language of the person's message, for what Gloxi says at the end.

    A rough guess from common words (``gloxi.bench.guess_language``); when it
    has nothing to go by, "â" and "î" without French letters mean Romanian,
    and otherwise the interface language (ADR 0009) is used. Catalan in a
    Valencian interface is answered in Valencian: the guess cannot tell them
    apart.
    """
    from gloxi.bench import guess_language

    interface = _interface_language()
    found = guess_language(text)
    if found is None:
        found = _by_request_words(text)
    if found is None and re.search("[âîÂÎ]", text) and not re.search("[çœêèûÇŒÊÈÛ]", text):
        found = "ro"
    if found is None or (found == "ca" and interface == "ca@valencia"):
        found = interface
    return found if found in SAY else "en"


# Short requests ("Pon el tema oscuro") have none of the common words the guess
# counts, and then Gloxi answered in the interface language (VM check 2026-12-09,
# a Spanish request answered in Ukrainian). Words of such requests, only for
# this fallback; a word two languages share is left out.
_REQUEST_WORDS = {
    "es": "pon activa desactiva abre lee busca muestra envía envia borra crea guarda tema oscuro "
    "claro archivo archivos carpeta carpetas documentos correo mensaje notas descargas "
    "música imágenes escritorio",
    "pl": "włącz wyłącz otwórz przeczytaj znajdź pokaż wyślij usuń utwórz zapisz motyw ciemny "
    "jasny plik pliki folder dokumenty poczta wiadomość notatki pobrane",
    "de": "schalte öffne lies suche zeige sende lösche erstelle speichere design dunkel hell "
    "datei dateien ordner dokumente nachricht notizen downloads",
    "fr": "active désactive ouvre lis cherche montre envoie supprime crée enregistre thème "
    "sombre clair fichier fichiers dossier documents courriel message notes téléchargements",
    "it": "attiva disattiva apri leggi cerca mostra invia elimina crea salva tema scuro "
    "chiaro file cartella documenti messaggio appunti scaricati",
    "pt": "ative desative abra leia procure mostre envie apague crie salve tema escuro "
    "claro arquivo arquivos pasta documentos mensagem notas transferências",
    "ca": "activa desactiva obre llegeix cerca mostra envia esborra crea desa tema fosc "
    "clar fitxer fitxers carpeta documents missatge notes baixades",
}


def _by_request_words(text: str) -> str | None:
    words = set(re.findall(r"[^\W\d_]+", text.lower()))
    best = [(len(words & set(vocab.split())), lang) for lang, vocab in _REQUEST_WORDS.items()]
    score, lang = max(best)
    ties = [b for b in best if b[0] == score]
    return lang if score and len(ties) == 1 else None


def _interface_language() -> str:
    for name in ("LANGUAGE", "LC_ALL", "LC_MESSAGES", "LANG"):
        value = os.environ.get(name, "")
        if value:
            first = value.split(":")[0].lower()
            if first[:2] == "ca" and "@valencia" in first:
                return "ca@valencia"
            return first[:2]
    return ""


@dataclass
class Facts:
    """What the model took from the email (step 3), checked."""

    title: str
    start: str  # YYYY-MM-DDTHH:MM, or "" when the email gives no day and time
    end: str
    location: str
    reply: str


def not_sent(text: str, outcome: ToolOutcome) -> str:
    """What Gloxi says when an email was not sent: a "no", no answer in time,
    a window that could not be shown or an error, in the language of ``text``."""
    say = SAY[language(text)]
    why = MailFlow._why_not(say, outcome)
    return _joined(say["not_sent"], why)


class MailFlow:
    def __init__(
        self,
        tools: FileTools,
        complete: Complete,
        *,
        today: date,
        user_turn: int,
        on_tool: Callable[[ToolOutcome], None] | None = None,
    ) -> None:
        self.tools = tools
        self.complete = complete
        self.today = today
        self.user_turn = user_turn
        self.on_tool = on_tool
        self.why = WHY["en"]
        self.stopped: ToolOutcome | None = None  # the first step Sandro did not run

    def run(self, text: str) -> Iterator[str]:
        lang = language(text)
        say, self.why = SAY[lang], WHY[lang]
        self.stopped = None
        read = self._find(text)
        if read is None:
            why = self._why_not(say, self.stopped)
            yield f"{say['not_read']} {why}" if why else say["no_mail"]
            return
        facts = self._facts(text, read)
        lines = []
        if facts is None or not facts.start:
            lines.append(say["no_time"])
        else:
            event = self._event(facts)
            if event.status == "done":
                lines.append(say["event"].format(title=facts.title, when=_when(facts.start)))
            else:
                lines.append(_joined(say["event_failed"], self._why_not(say, event)))
        reply = facts.reply if facts is not None else ""
        draft = self._draft(read.result, reply) if reply else None
        if draft is not None and draft.status == "done":
            to = _draft_to(draft) or _reply_address(read.result)
            lines.append(say["draft"].format(to=to) + "\n\n" + reply)
        else:
            lines.append(_joined(say["draft_failed"], self._why_not(say, draft)))
        yield "\n\n".join(lines)

    @staticmethod
    def _why_not(say: dict[str, str], outcome: ToolOutcome | None) -> str:
        """Why a step did not run, when Sandro said so: a "no", or no answer
        in time, or a window that could not be shown are not "no email";
        nor is an error of the program itself (VM check 2026-11-24)."""
        if outcome is None:
            return ""
        if outcome.status == "error":  # the program failed: not "no email" either
            return say["tool_error"]
        if outcome.status != "denied":
            return ""
        return say.get(outcome.code, "")

    # -- steps ----------------------------------------------------------------

    def _call(self, tool: str, operation: str, arguments: dict[str, Any], reason: str):
        name = self.tools.function_for(tool, operation) or ""
        raw = json.dumps({**arguments, "reason": reason}, ensure_ascii=False)
        outcome = self.tools.call(name, raw, user_turn=self.user_turn)
        if self.on_tool:
            self.on_tool(outcome)
        if outcome.status != "done" and self.stopped is None:
            self.stopped = outcome
        return outcome

    def _find(self, text: str) -> ToolOutcome | None:
        """Steps 1–2: the email the person means, read."""
        listing = self._call(MAIL_TOOL, "list_messages", {"limit": LATEST}, self.why["find"])
        result = listing.result if isinstance(listing.result, dict) else {}
        messages = result.get("messages")
        found = [m for m in (messages if isinstance(messages, list) else ()) if isinstance(m, dict)]
        uids = [m["uid"] for m in found if _uid(m.get("uid"))]
        if listing.status != "done" or not uids:
            return None
        uid = uids[0] if len(uids) == 1 else self._choose(text, listing, uids)
        if uid is None:
            return None
        arguments: dict[str, Any] = {"uid": uid}
        if isinstance(result.get("account"), str):
            arguments["account"] = result["account"]
        read = self._call(MAIL_TOOL, "read_message", arguments, self.why["read"])
        if read.status != "done" or not isinstance(read.result, dict):
            return None
        return read

    def _choose(self, text: str, listing: ToolOutcome, uids: list[int]) -> int | None:
        messages: list[Message] = [
            {"role": "system", "content": CHOOSE_PROMPT},
            {
                "role": "user",
                "content": f"The user wrote: {text}\n\nTheir latest emails:\n{listing.for_model}",
            },
        ]
        answer = self._json(messages, {**CHOOSE_SCHEMA, "properties": {"uid": {"enum": uids}}})
        uid = answer.get("uid") if answer else None
        return uid if _uid(uid) and uid in uids else None

    def _facts(self, text: str, read: ToolOutcome) -> Facts | None:
        """Step 3: the meeting and the answer, from the email."""
        email = read.result if isinstance(read.result, dict) else {}
        sent = _sent(email.get("date"))
        letter = read.for_model
        if len(letter) > MAX_EMAIL_CHARS + 1000:
            letter = letter[: MAX_EMAIL_CHARS + 1000]
        messages: list[Message] = [
            {
                "role": "system",
                "content": f"{EXTRACT_PROMPT}\n\nToday is {_day(self.today)}. "
                + (
                    f"The email was sent on {_day(sent)}."
                    if sent is not None
                    # An unreadable Date is not today: "tomorrow" in it is unknown.
                    else "The day the email was sent is not known."
                ),
            },
            {"role": "user", "content": f"The user asked: {text}\n\nThe email:\n{letter}"},
        ]
        answer = self._json(messages, EXTRACT_SCHEMA)
        if answer is None:
            return None
        return _checked(answer, fallback_title=str(email.get("subject") or ""))

    def _event(self, facts: Facts) -> ToolOutcome:
        arguments = {"title": facts.title, "start": facts.start, "end": facts.end}
        if facts.location:
            arguments["location"] = facts.location
        return self._call(CALENDAR_TOOL, "create_event", arguments, self.why["event"])

    def _draft(self, email: dict[str, Any], reply: str) -> ToolOutcome | None:
        to = _reply_address(email)
        account = email.get("account")
        if isinstance(account, str):
            account = plain_line(account)
        if not account:
            got = getaddresses([str(email.get("to") or "")])
            account = got[0][1] if got else ""
        if not to or not isinstance(account, str) or not account:
            return None
        # One plain line, bounded: no line breaks, control or direction marks.
        subject = plain_line(str(email.get("subject") or ""))[:MAX_SUBJECT].strip()
        if not re.match(r"(?i)re\s*:", subject):
            subject = f"Re: {subject}".strip()
        arguments: dict[str, Any] = {
            "account": account,
            "to": [to],
            "subject": subject,
            "text": reply,
        }
        message_id = email.get("message_id")
        if isinstance(message_id, str) and _MESSAGE_ID.fullmatch(message_id):
            arguments["in_reply_to"] = message_id
        return self._call(MAIL_TOOL, "save_draft", arguments, self.why["draft"])

    def _json(self, messages: list[Message], schema: dict) -> dict | None:
        try:
            text = self.complete(messages, schema)
        except ModelUnavailable:
            raise  # said like any other message the model could not answer
        except ModelError:
            return None
        try:
            value = json.loads(text.strip().removeprefix("```json").removesuffix("```"))
        except (ValueError, RecursionError):  # also nested too deep
            return None
        return value if isinstance(value, dict) else None


def _checked(answer: dict[str, Any], *, fallback_title: str) -> Facts:
    def text(key: str, limit: int) -> str:
        value = answer.get(key)
        return value.strip()[:limit] if isinstance(value, str) else ""

    # A title and a place are one line in the Sandro window: no breaks or direction marks.
    title = plain_line(text("title", MAX_TITLE) or fallback_title)[:MAX_TITLE]
    # One day only: "2026-11-27, 2026-11-28" is not the first of them.
    day = text("date", 11)
    day = day if len(day) <= 10 else ""
    start_time, end_time = text("start_time", 5), text("end_time", 5)
    day = _fixed_day(day, text("weekday", 10), answer.get("day_of_month"))
    start = end = ""
    if _DAY.match(day) and _TIME.match(start_time):
        try:
            begins = datetime.fromisoformat(f"{day}T{start_time}")
        except ValueError:
            begins = None
        if begins is not None:
            ends = begins + timedelta(hours=EVENT_HOURS)
            if _TIME.match(end_time):
                later = datetime.fromisoformat(f"{day}T{end_time}")
                if later > begins:
                    ends = later
            start, end = begins.strftime("%Y-%m-%dT%H:%M"), ends.strftime("%Y-%m-%dT%H:%M")
    place = plain_line(text("location", MAX_TITLE))
    return Facts(title, start, end, place, text("reply", MAX_REPLY))


# How far from the model's date the day it named may be: a week each way.
MAX_SHIFT = 7


def _fixed_day(day: str, weekday: str, day_of_month: Any) -> str:
    """The model's date, moved to the nearest day that is the weekday and the
    day of the month it also gave: "Friday", 27 and "2026-11-25" make
    2026-11-27. Unchanged when they do not fit any day near it."""
    if not _DAY.match(day):
        return day
    try:
        given = date.fromisoformat(day)
    except ValueError:
        return day
    wanted = _WEEKDAYS.index(weekday) if weekday in _WEEKDAYS else None
    number = day_of_month if isinstance(day_of_month, int) and 1 <= day_of_month <= 31 else None
    if wanted is None and number is None:
        return day

    def fits(d: date) -> bool:
        return (wanted is None or d.weekday() == wanted) and (number is None or d.day == number)

    for shift in range(MAX_SHIFT + 1):
        for d in (given + timedelta(days=shift), given - timedelta(days=shift)):
            if fits(d):
                return d.isoformat()
    return day


def _uid(value: Any) -> bool:
    """A uid of the mail program: a positive integer, never a boolean (true is 1)."""
    return isinstance(value, int) and not isinstance(value, bool) and value > 0


_MESSAGE_ID = re.compile(r"<[^<>@\s]+@[^<>@\s]+>")


def _draft_to(draft: ToolOutcome) -> str:
    """Whom the saved draft is to: what the person saw in the Sandro window.

    Gloxi may have put an address the person wrote in place of the email's
    sender (tools._MailSeen); the answer has to name that one, not the sender.
    """
    arguments = draft.arguments if isinstance(draft.arguments, dict) else {}
    to = arguments.get("to")
    to = [to] if isinstance(to, str) else to if isinstance(to, list) else []
    got = [a for _, a in getaddresses([str(t) for t in to]) if "@" in a]
    return ", ".join(got)


_DIRECTION = re.compile("[\\u061c\\u200e\\u200f\\u202a-\\u202e\\u2066-\\u2069]")


def _reply_address(email: dict[str, Any]) -> str:
    """Where an answer goes: Reply-To when the email has one, else its sender."""
    for key in ("reply_to", "from"):
        header = email.get(key) or ""
        if not isinstance(header, str):
            continue
        # Direction marks are invisible and can make an address look like another.
        header = _DIRECTION.sub("", header)
        got = [a for _, a in getaddresses([header]) if "@" in a]
        if got:
            return got[0]
    return ""


def _sent(value: Any, zone: tzinfo | None = None) -> date | None:
    """The day the email was sent, on the person's clock (``zone``, else this
    computer's): "tomorrow" in a letter from another time zone is their day."""
    if not isinstance(value, str) or not value:
        return None
    try:
        sent = datetime.fromisoformat(value)
    except ValueError:
        try:
            sent = parsedate_to_datetime(value)
        except (TypeError, ValueError, IndexError):
            return None
    if sent.tzinfo is not None and sent.utcoffset() is not None:
        # A year at the end of the calendar cannot move: the day as written.
        with contextlib.suppress(OverflowError, ValueError, OSError):
            sent = sent.astimezone(zone)
    return sent.date()


def _day(day: date) -> str:
    return f"{_WEEKDAYS[day.weekday()]}, {day.isoformat()}"


def _when(start: str) -> str:
    """27.11.2026, 15:00"""
    begins = datetime.fromisoformat(start)
    return f"{begins.day:02d}.{begins.month:02d}.{begins.year}, {begins:%H:%M}"
