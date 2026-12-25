# SPDX-License-Identifier: GPL-3.0-or-later
"""What Gloxi says when it cannot take a time as it is, in the languages of the secretary.

``days`` are the weekday names, Monday first. Written from grammar, not checked by native
speakers.
"""

from __future__ import annotations

# ``kinds`` follows ``gloxi.when_words.REPEATS``, split by "|".
KEYS = (
    "days", "which", "weekday", "past", "invalid", "no_repeat", "hour",
    "month_day", "year_date", "repeats", "kinds", "no_end",
)  # fmt: skip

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
            "Такого повторення я ще не вмію задати, тому нічого не записано. Можна щодня, у будні, "
            "у вихідні, щотижня чи раз на два тижні в один день, щомісяця або щороку."
        ),
        ("О котрій: {first} чи {second}? Напишіть прохання ще раз із часом у такому вигляді."),
        "Якого числа щомісяця? Напишіть прохання ще раз із числом.",
        "Якого дня щороку? Напишіть прохання ще раз із датою.",
        "Повторюється {how}.",
        "щодня|у будні|у вихідні|щотижня|раз на два тижні|щомісяця|щороку",
        "Повтор із кінцевою датою чи кількістю разів я ще не вмію задати, тому нічого не записано.",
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
            "I cannot set that repeat yet, so nothing was saved. A reminder can repeat every day, "
            "on weekdays, at weekends, every week or every two weeks on one day, monthly or yearly."
        ),
        ("Which time: {first} or {second}? Please say it again with the time written like that."),
        "On which day of the month? Please say it again with the day.",
        "On which date each year? Please say it again with the date.",
        "Repeats {how}.",
        "every day|on weekdays|at weekends|every week|every two weeks|every month|every year",
        (
            "I cannot set a repeat that ends on a date or after a number of times yet, so "
            "nothing was saved."
        ),
    ),
    "es": (
        "lunes,martes,miércoles,jueves,viernes,sábado,domingo",
        ("Se puede entender de dos maneras: {first} o {second}. Repítelo con el nombre del mes."),
        "El día de la semana no coincide con la fecha: es {date}. Repítelo.",
        "Esa hora ya ha pasado: {date}. Repítelo.",
        "Esa fecha no existe. Repítelo.",
        (
            "Todavía no sé programar esa repetición, así que no he guardado nada. Un recordatorio "
            "puede repetirse cada día, entre semana, los fines de semana, cada semana o cada dos "
            "semanas en un mismo día, cada mes o cada año."
        ),
        ("¿A qué hora: {first} o {second}? Repítelo con la hora escrita así."),
        "¿Qué día de cada mes? Repítelo con el día.",
        "¿Qué fecha de cada año? Repítelo con la fecha.",
        "Se repite {how}.",
        "cada día|entre semana|los fines de semana|cada semana|cada dos semanas|cada mes|cada año",
        (
            "Todavía no sé programar una repetición con fecha final o número de veces, así "
            "que no he guardado nada."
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
            "Nie umiem jeszcze ustawić takiego powtarzania, więc nic nie zapisano. Przypomnienie "
            "może się powtarzać codziennie, w dni robocze, w weekendy, co tydzień lub co dwa "
            "tygodnie w jeden dzień, co miesiąc albo co roku."
        ),
        ("O której: {first} czy {second}? Powiedz jeszcze raz z godziną zapisaną w ten sposób."),
        "Którego dnia miesiąca? Powiedz jeszcze raz z numerem dnia.",
        "Którego dnia w roku? Powiedz jeszcze raz z datą.",
        "Powtarza się {how}.",
        "codziennie|w dni robocze|w weekendy|co tydzień|co dwa tygodnie|co miesiąc|co roku",
        (
            "Nie umiem jeszcze ustawić powtarzania z datą końcową lub liczbą razy, więc nic "
            "nie zapisano."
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
            "Diese Wiederholung kann ich noch nicht einstellen, deshalb wurde nichts gespeichert. "
            "Eine Erinnerung kann sich täglich, werktags, am Wochenende, wöchentlich oder alle "
            "zwei Wochen an einem Tag, monatlich oder jährlich wiederholen."
        ),
        (
            "Um wie viel Uhr: {first} oder {second}? Sag es bitte noch einmal mit "
            "der Uhrzeit so geschrieben."
        ),
        "An welchem Tag im Monat? Sag es bitte noch einmal mit dem Tag.",
        "An welchem Datum jedes Jahr? Sag es bitte noch einmal mit dem Datum.",
        "Wiederholt sich {how}.",
        "täglich|werktags|am Wochenende|jede Woche|alle zwei Wochen|jeden Monat|jedes Jahr",
        (
            "Eine Wiederholung mit Enddatum oder Anzahl kann ich noch nicht einstellen, "
            "deshalb wurde nichts gespeichert."
        ),
    ),
    "fr": (
        "lundi,mardi,mercredi,jeudi,vendredi,samedi,dimanche",
        ("Cela peut se lire de deux façons : {first} ou {second}. Redites-le avec le nom du mois."),
        "Le jour de la semaine ne correspond pas à la date : c'est {date}. Redites-le.",
        "Ce moment est déjà passé : {date}. Redites-le.",
        "Cette date n'existe pas. Redites-le.",
        (
            "Je ne sais pas encore programmer cette répétition, rien n'a donc été enregistré. Un "
            "rappel peut se répéter chaque jour, en semaine, le week-end, chaque semaine ou toutes "
            "les deux semaines le même jour, chaque mois ou chaque année."
        ),
        ("À quelle heure : {first} ou {second} ? Redites-le avec l'heure écrite ainsi."),
        "Quel jour du mois ? Redites-le avec le jour.",
        "À quelle date chaque année ? Redites-le avec la date.",
        "Se répète {how}.",
        (
            "chaque jour|en semaine|le week-end|chaque semaine|toutes les deux semaines|chaque "
            "mois|chaque année"
        ),
        (
            "Je ne sais pas encore programmer une répétition avec une date de fin ou un "
            "nombre de fois, rien n'a donc été enregistré."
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
            "promemoria può ripetersi ogni giorno, nei giorni feriali, nel fine settimana, ogni "
            "settimana o ogni due settimane nello stesso giorno, ogni mese o ogni anno."
        ),
        ("A che ora: {first} o {second}? Ripetilo con l'ora scritta così."),
        "Che giorno del mese? Ripetilo con il giorno.",
        "In quale data ogni anno? Ripetilo con la data.",
        "Si ripete {how}.",
        (
            "ogni giorno|nei giorni feriali|nel fine settimana|ogni settimana|ogni due "
            "settimane|ogni mese|ogni anno"
        ),
        (
            "Non so ancora impostare una ripetizione con una data di fine o un numero di "
            "volte, quindi non ho salvato nulla."
        ),
    ),
    "ro": (
        "luni,marți,miercuri,joi,vineri,sâmbătă,duminică",
        ("Se poate citi în două feluri: {first} sau {second}. Spuneți din nou, cu numele lunii."),
        "Ziua săptămânii nu se potrivește cu data: este {date}. Spuneți din nou.",
        "Momentul acesta a trecut deja: {date}. Spuneți din nou.",
        "Nu există o astfel de dată. Spuneți din nou.",
        (
            "Nu pot încă seta această repetare, așa că nu s-a salvat nimic. Un memento se poate "
            "repeta zilnic, în zilele lucrătoare, în weekend, săptămânal sau o dată la două "
            "săptămâni în aceeași zi, lunar sau anual."
        ),
        ("La ce oră: {first} sau {second}? Spuneți din nou, cu ora scrisă astfel."),
        "În ce zi a lunii? Spuneți din nou, cu ziua.",
        "La ce dată în fiecare an? Spuneți din nou, cu data.",
        "Se repetă {how}.",
        "zilnic|în zilele lucrătoare|în weekend|săptămânal|o dată la două săptămâni|lunar|anual",
        (
            "Nu pot încă seta o repetare cu dată de sfârșit sau număr de ori, așa că nu s-a "
            "salvat nimic."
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
            "Takové opakování zatím nastavit neumím, takže se nic neuložilo. Připomínka se může "
            "opakovat denně, v pracovní dny, o víkendech, každý týden nebo každé dva týdny v jeden "
            "den, každý měsíc nebo každý rok."
        ),
        ("V kolik: {first}, nebo {second}? Řekněte to prosím znovu s časem zapsaným takto."),
        "Kolikátého v měsíci? Řekněte to prosím znovu s číslem dne.",
        "Kterého dne v roce? Řekněte to prosím znovu s datem.",
        "Opakuje se {how}.",
        "denně|v pracovní dny|o víkendech|každý týden|každé dva týdny|každý měsíc|každý rok",
        "Opakování s koncovým datem nebo počtem zatím nastavit neumím, takže se nic neuložilo.",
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
            "Tokio kartojimo dar nemoku nustatyti, todėl niekas neįrašyta. Priminimas gali "
            "kartotis kasdien, darbo dienomis, savaitgaliais, kas savaitę arba kas dvi savaites tą "
            "pačią dieną, kas mėnesį arba kasmet."
        ),
        ("Kurią valandą: {first} ar {second}? Pasakykite dar kartą, laiką užrašę taip."),
        "Kurią mėnesio dieną? Pasakykite dar kartą su diena.",
        "Kurią metų dieną? Pasakykite dar kartą su data.",
        "Kartojasi {how}.",
        "kasdien|darbo dienomis|savaitgaliais|kas savaitę|kas dvi savaites|kas mėnesį|kasmet",
        (
            "Kartojimo su pabaigos data ar kartų skaičiumi dar nemoku nustatyti, todėl "
            "niekas neįrašyta."
        ),
    ),
    "ca": (
        "dilluns,dimarts,dimecres,dijous,divendres,dissabte,diumenge",
        ("Es pot llegir de dues maneres: {first} o {second}. Torna-ho a dir amb el nom del mes."),
        "El dia de la setmana no coincideix amb la data: és {date}. Torna-ho a dir.",
        "Aquest moment ja ha passat: {date}. Torna-ho a dir.",
        "Aquesta data no existeix. Torna-ho a dir.",
        (
            "Encara no sé programar aquesta repetició, així que no he desat res. Un recordatori es "
            "pot repetir cada dia, entre setmana, els caps de setmana, cada setmana o cada dues "
            "setmanes el mateix dia, cada mes o cada any."
        ),
        ("A quina hora: {first} o {second}? Torna-ho a dir amb l'hora escrita així."),
        "Quin dia de cada mes? Torneu-ho a dir amb el dia.",
        "Quina data de cada any? Torneu-ho a dir amb la data.",
        "Es repeteix {how}.",
        (
            "cada dia|entre setmana|els caps de setmana|cada setmana|cada dues setmanes|cada "
            "mes|cada any"
        ),
        (
            "Encara no sé programar una repetició amb data final o nombre de vegades, així "
            "que no he desat res."
        ),
    ),
    "gl": (
        "luns,martes,mércores,xoves,venres,sábado,domingo",
        "Pódese ler de dúas maneiras: {first} ou {second}. Repíteo co nome do mes.",
        "O día da semana non coincide coa data: é {date}. Repíteo.",
        "Ese momento xa pasou: {date}. Repíteo.",
        "Esa data non existe. Repíteo.",
        (
            "Aínda non sei programar esa repetición, así que non gardei nada. Un recordatorio pode "
            "repetirse cada día, entre semana, as fins de semana, cada semana ou cada dúas semanas "
            "no mesmo día, cada mes ou cada ano."
        ),
        ("A que hora: {first} ou {second}? Repíteo coa hora escrita así."),
        "Que día de cada mes? Repíteo co día.",
        "Que data de cada ano? Repíteo coa data.",
        "Repítese {how}.",
        "cada día|entre semana|as fins de semana|cada semana|cada dúas semanas|cada mes|cada ano",
        (
            "Aínda non sei programar unha repetición con data final ou número de veces, así "
            "que non gardei nada."
        ),
    ),
    "eu": (
        "astelehena,asteartea,asteazkena,osteguna,ostirala,larunbata,igandea",
        ("Bi eratara irakur daiteke: {first} edo {second}. Esan berriro hilabetearen izenarekin."),
        "Asteko eguna ez dator bat datarekin: {date} da. Esan berriro.",
        "Une hori igaro da jada: {date}. Esan berriro.",
        "Data hori ez da existitzen. Esan berriro.",
        (
            "Oraindik ezin dut errepikapen hori ezarri, beraz ez dut ezer gorde. Oroigarri bat "
            "egunero, lanegunetan, asteburuetan, astero edo bi astean behin egun berean, hilero "
            "edo urtero errepika daiteke."
        ),
        ("Zer ordutan: {first} edo {second}? Esan berriro ordua horrela idatzita."),
        "Hilaren zein egunetan? Esan berriro egunarekin.",
        "Urteko zein datatan? Esan berriro datarekin.",
        "Errepikapena: {how}.",
        "egunero|lanegunetan|asteburuetan|astero|bi astean behin|hilero|urtero",
        (
            "Oraindik ezin dut amaiera-data edo kopurua duen errepikapenik ezarri, beraz ez "
            "dut ezer gorde."
        ),
    ),
    "pt": (
        "segunda-feira,terça-feira,quarta-feira,quinta-feira,sexta-feira,sábado,domingo",
        ("Pode ler-se de duas maneiras: {first} ou {second}. Diga de novo com o nome do mês."),
        "O dia da semana não coincide com a data: é {date}. Diga de novo.",
        "Esse momento já passou: {date}. Diga de novo.",
        "Essa data não existe. Diga de novo.",
        (
            "Ainda não sei programar essa repetição, por isso nada foi guardado. Um lembrete pode "
            "repetir-se todos os dias, nos dias úteis, aos fins de semana, todas as semanas ou de "
            "duas em duas semanas no mesmo dia, todos os meses ou todos os anos."
        ),
        ("A que horas: {first} ou {second}? Diga de novo com a hora escrita assim."),
        "Em que dia do mês? Diga de novo com o dia.",
        "Em que data de cada ano? Diga de novo com a data.",
        "Repete-se {how}.",
        (
            "todos os dias|nos dias úteis|aos fins de semana|todas as semanas|de duas em duas "
            "semanas|todos os meses|todos os anos"
        ),
        (
            "Ainda não sei programar uma repetição com data final ou número de vezes, por "
            "isso nada foi guardado."
        ),
    ),
}

SAY: dict[str, dict[str, str]] = {
    lang: dict(zip(KEYS, texts, strict=True)) for lang, texts in _TEXTS.items()
}
