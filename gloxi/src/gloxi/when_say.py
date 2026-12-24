# SPDX-License-Identifier: GPL-3.0-or-later
"""What Gloxi says when it cannot take a time as it is, in the languages of the secretary.

``days`` are the weekday names, Monday first. Written from grammar, not checked by native
speakers.
"""

from __future__ import annotations

KEYS = ("days", "which", "weekday", "past", "invalid", "no_repeat")

_TEXTS: dict[str, tuple[str, ...]] = {
    "uk": (
        "понеділок,вівторок,середа,четвер,п'ятниця,субота,неділя",
        (
            "Це можна прочитати двома способами: {first} чи {second}. Напишіть прохання "
            "ще раз із назвою місяця."
        ),
        "День тижня не збігається з датою: це {date}. Напишіть прохання ще раз.",
        "Цей час уже минув: {date}. Напишіть прохання ще раз.",
        "Такої дати немає. Напишіть прохання ще раз.",
        (
            "Такого повторення я ще не вмію задати, тому нічого не записано. Нагадування "
            "можуть повторюватися щодня, у будні або у вихідні."
        ),
    ),
    "en": (
        "Monday,Tuesday,Wednesday,Thursday,Friday,Saturday,Sunday",
        (
            "That can be read two ways: {first} or {second}. Please say it again with the"
            " name of the month."
        ),
        "The weekday does not match the date: it is {date}. Please say it again.",
        "That time has already passed: {date}. Please say it again.",
        "There is no such date. Please say it again.",
        (
            "I cannot set that repeat yet, so nothing was saved. A reminder can repeat "
            "every day, on weekdays or at weekends."
        ),
    ),
    "es": (
        "lunes,martes,miércoles,jueves,viernes,sábado,domingo",
        ("Se puede entender de dos maneras: {first} o {second}. Repítelo con el nombre del mes."),
        "El día de la semana no coincide con la fecha: es {date}. Repítelo.",
        "Esa hora ya ha pasado: {date}. Repítelo.",
        "Esa fecha no existe. Repítelo.",
        (
            "Todavía no sé programar esa repetición, así que no he guardado nada. Un "
            "recordatorio puede repetirse cada día, entre semana o los fines de semana."
        ),
    ),
    "pl": (
        "poniedziałek,wtorek,środa,czwartek,piątek,sobota,niedziela",
        (
            "Można to odczytać na dwa sposoby: {first} albo {second}. Powiedz jeszcze raz"
            " z nazwą miesiąca."
        ),
        "Dzień tygodnia nie zgadza się z datą: to {date}. Powiedz jeszcze raz.",
        "Ten termin już minął: {date}. Powiedz jeszcze raz.",
        "Nie ma takiej daty. Powiedz jeszcze raz.",
        (
            "Nie umiem jeszcze ustawić takiego powtarzania, więc nic nie zapisano. "
            "Przypomnienie może się powtarzać codziennie, w dni robocze lub w weekendy."
        ),
    ),
    "de": (
        "Montag,Dienstag,Mittwoch,Donnerstag,Freitag,Samstag,Sonntag",
        (
            "Das kann man zweifach lesen: {first} oder {second}. Sag es bitte noch einmal"
            " mit dem Monatsnamen."
        ),
        ("Wochentag und Datum passen nicht zusammen: Es ist {date}. Sag es bitte noch einmal."),
        "Dieser Zeitpunkt ist schon vorbei: {date}. Sag es bitte noch einmal.",
        "Dieses Datum gibt es nicht. Sag es bitte noch einmal.",
        (
            "Diese Wiederholung kann ich noch nicht einstellen, deshalb wurde nichts "
            "gespeichert. Eine Erinnerung kann sich täglich, werktags oder am Wochenende "
            "wiederholen."
        ),
    ),
    "fr": (
        "lundi,mardi,mercredi,jeudi,vendredi,samedi,dimanche",
        ("Cela peut se lire de deux façons : {first} ou {second}. Redites-le avec le nom du mois."),
        "Le jour de la semaine ne correspond pas à la date : c'est {date}. Redites-le.",
        "Ce moment est déjà passé : {date}. Redites-le.",
        "Cette date n'existe pas. Redites-le.",
        (
            "Je ne sais pas encore programmer cette répétition, rien n'a donc été "
            "enregistré. Un rappel peut se répéter chaque jour, en semaine ou le week-"
            "end."
        ),
    ),
    "it": (
        "lunedì,martedì,mercoledì,giovedì,venerdì,sabato,domenica",
        ("Si può leggere in due modi: {first} oppure {second}. Ripetilo con il nome del mese."),
        "Il giorno della settimana non corrisponde alla data: è {date}. Ripetilo.",
        "Quel momento è già passato: {date}. Ripetilo.",
        "Questa data non esiste. Ripetilo.",
        (
            "Non so ancora impostare questa ripetizione, quindi non ho salvato nulla. Un "
            "promemoria può ripetersi ogni giorno, nei giorni feriali o nel fine "
            "settimana."
        ),
    ),
    "ro": (
        "luni,marți,miercuri,joi,vineri,sâmbătă,duminică",
        ("Se poate citi în două feluri: {first} sau {second}. Spuneți din nou, cu numele lunii."),
        "Ziua săptămânii nu se potrivește cu data: este {date}. Spuneți din nou.",
        "Momentul acesta a trecut deja: {date}. Spuneți din nou.",
        "Nu există o astfel de dată. Spuneți din nou.",
        (
            "Nu pot încă seta această repetare, așa că nu s-a salvat nimic. Un memento se"
            " poate repeta zilnic, în zilele lucrătoare sau în weekend."
        ),
    ),
    "cs": (
        "pondělí,úterý,středa,čtvrtek,pátek,sobota,neděle",
        (
            "Dá se to číst dvěma způsoby: {first}, nebo {second}. Řekněte to prosím znovu"
            " s názvem měsíce."
        ),
        "Den v týdnu neodpovídá datu: je to {date}. Řekněte to prosím znovu.",
        "Tento čas už uplynul: {date}. Řekněte to prosím znovu.",
        "Takové datum neexistuje. Řekněte to prosím znovu.",
        (
            "Takové opakování zatím nastavit neumím, takže se nic neuložilo. Připomínka "
            "se může opakovat denně, v pracovní dny nebo o víkendech."
        ),
    ),
    "lt": (
        (
            "pirmadienis,antradienis,trečiadienis,ketvirtadienis,penktadienis,šeštadienis"
            ",sekmadienis"
        ),
        (
            "Tai galima suprasti dvejopai: {first} arba {second}. Pasakykite dar kartą su"
            " mėnesio pavadinimu."
        ),
        "Savaitės diena nesutampa su data: tai {date}. Pasakykite dar kartą.",
        "Šis laikas jau praėjo: {date}. Pasakykite dar kartą.",
        "Tokios datos nėra. Pasakykite dar kartą.",
        (
            "Tokio kartojimo dar nemoku nustatyti, todėl niekas neįrašyta. Priminimas "
            "gali kartotis kasdien, darbo dienomis arba savaitgaliais."
        ),
    ),
    "ca": (
        "dilluns,dimarts,dimecres,dijous,divendres,dissabte,diumenge",
        ("Es pot llegir de dues maneres: {first} o {second}. Torna-ho a dir amb el nom del mes."),
        "El dia de la setmana no coincideix amb la data: és {date}. Torna-ho a dir.",
        "Aquest moment ja ha passat: {date}. Torna-ho a dir.",
        "Aquesta data no existeix. Torna-ho a dir.",
        (
            "Encara no sé programar aquesta repetició, així que no he desat res. Un "
            "recordatori es pot repetir cada dia, els dies laborables o els caps de "
            "setmana."
        ),
    ),
    "gl": (
        "luns,martes,mércores,xoves,venres,sábado,domingo",
        "Pódese ler de dúas maneiras: {first} ou {second}. Repíteo co nome do mes.",
        "O día da semana non coincide coa data: é {date}. Repíteo.",
        "Ese momento xa pasou: {date}. Repíteo.",
        "Esa data non existe. Repíteo.",
        (
            "Aínda non sei programar esa repetición, así que non gardei nada. Un "
            "recordatorio pode repetirse cada día, nos días laborables ou nas fins de "
            "semana."
        ),
    ),
    "eu": (
        "astelehena,asteartea,asteazkena,osteguna,ostirala,larunbata,igandea",
        ("Bi eratara irakur daiteke: {first} edo {second}. Esan berriro hilabetearen izenarekin."),
        "Asteko eguna ez dator bat datarekin: {date} da. Esan berriro.",
        "Une hori igaro da jada: {date}. Esan berriro.",
        "Data hori ez da existitzen. Esan berriro.",
        (
            "Oraindik ezin dut errepikapen hori ezarri, beraz ez dut ezer gorde. "
            "Oroigarri bat egunero, lanegunetan edo asteburuetan errepika daiteke."
        ),
    ),
    "pt": (
        "segunda-feira,terça-feira,quarta-feira,quinta-feira,sexta-feira,sábado,domingo",
        ("Pode ler-se de duas maneiras: {first} ou {second}. Diga de novo com o nome do mês."),
        "O dia da semana não coincide com a data: é {date}. Diga de novo.",
        "Esse momento já passou: {date}. Diga de novo.",
        "Essa data não existe. Diga de novo.",
        (
            "Ainda não sei programar essa repetição, por isso nada foi guardado. Um "
            "lembrete pode repetir-se todos os dias, nos dias úteis ou aos fins de "
            "semana."
        ),
    ),
}

SAY: dict[str, dict[str, str]] = {
    lang: dict(zip(KEYS, texts, strict=True)) for lang, texts in _TEXTS.items()
}
