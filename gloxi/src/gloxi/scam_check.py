# SPDX-License-Identifier: GPL-3.0-or-later
""" "Is this a scam?" for a pasted message, as fixed rules (docs/adr/0042).

The person pastes a letter, an SMS or a chat message and asks whether it is
fraud. No model reads it: fixed rules look for the usual signs (a code or
card number asked for, money, haste, a "relative" with a new number, remote
access programs, an address that only looks like a bank's) and fixed
sentences say what was found and what to do. So the pasted text cannot talk
Gloxi into anything, nothing leaves the computer, and no link is opened.

Gloxi never says that a message is safe: finding nothing is said as such.
The pasted text is not kept in the conversation (``KEPT``), so a later turn
cannot act on it and it does not reach a cloud model; the codes and card
numbers in it are not stored either.

Ukrainian, English and Spanish (Russian and Polish signs too: such messages
arrive); other languages get the English answer. The Polish sentences are used
by gloxi.official_letter. Off until measured: ``[tools]
scam_check`` or ``GLOXI_SCAM_CHECK``.
"""

from __future__ import annotations

import ipaddress
import re
from bisect import bisect_right
from dataclasses import dataclass

from gloxi.tools import _fold, plain_line

# Longer pastes are cut: the signs of a scam are not on page ten.
MAX_TEXT = 20_000
# The question itself is looked for this close to the start or the end.
ASK_WINDOW = 200
# Less than this around the question is no message to check.
MIN_MESSAGE = 20
MAX_HOSTS = 3
MAX_HOST = 60

# What stands in the history for the pasted text.
KEPT = "[A message the person asked to check for fraud. Its text is not kept.]"


def _rx(*patterns: str) -> re.Pattern[str]:
    """Patterns matched against folded text, so they are folded the same way.

    Folding lowercases: never write an uppercase escape (``\\S``, ``\\W``) here.
    """
    return re.compile("|".join(f"(?:{_fold(p)})" for p in patterns))


# The person's question. "Scam" alone is not one: the words must ask.
_ASK = _rx(
    r"\b(це|чи|схоже)\b[^.\n]{0,40}(шахра|розвод|фішинг|лохотрон)",
    r"\b(перевір|глянь|подивись)[^.\n]{0,60}(шахра|фішинг)",
    r"\b(перевір|глянь|подивись)[^.\n]{0,40}підозріл\w* (лист|повідомл|смс|sms)",
    r"\bis (this|it|that)\b[^.\n]{0,40}\b(scam|fraud|phishing)",
    r"\b(check|look at)\b[^.\n]{0,60}\b(scam|fraud|phishing)",
    r"\b(check|look at)\b[^.\n]{0,20}\bsuspicious (message|email|text|sms)",
    r"\b(looks?|sounds?) like (a )?(scam|fraud|phishing)",
    r"\b(es|parece|sera)\b[^.\n]{0,40}\b(estafa|fraude|timo|phishing)",
    r"\b(revisa|comprueba|mira)\b[^.\n]{0,60}\b(estafa|fraude|timo|phishing)",
    r"\b(revisa|comprueba|mira)\b[^.\n]{0,30}\b(mensaje|correo|sms) sospechoso",
)

# A sentence that warns against telling a code is what a real bank writes.
_WARNS = _rx(
    r"(нікому|ніколи|никому|никогда)[^.!?\n]{0,30}(не )?(кажіть|повідомляйте|називайте|"
    r"передавайте|надсилайте|говорите|сообщайте|называйте)"
    r"(?![^.!?\n]{0,10}про (це|цей|цю)(?![^.!?\n]{0,15}(код|парол|пін)))"
    r"[^.!?\n]*",
    r"не (кажіть|повідомляйте|називайте|передавайте|сообщайте|называйте)[^.!?\n]{0,20}нікому"
    r"[^.!?\n]*",
    r"\b(never|do not|don't) (share|tell|give|send|disclose)\b[^.!?\n]*",
    r"\b(nunca|no) (compartas?|comparta|facilites?|facilite|des|de|digas?|diga)\b[^.!?\n]*",
    r"\bwe will never ask\b[^.!?\n]*",
    r"\bnunca (te|le) pediremos\b[^.!?\n]*",
    r"\b(nigdy )?nie (podawaj|udostępniaj|przekazuj)\b[^.!?\n]*",
    r"\bnigdy nie (prosimy|poprosimy)\b[^.!?\n]*",
)

_SECRET = r"(код\b|коду\b|кодом\b|пароль|паролі|пін-?код|\bpin\b|cvv|cvc|\bcode\b|password|\botp\b|clave\b|contrasena|codigo)"  # noqa: E501
_SECRET_PL = r"(\bkod\b|kodu\b|kodem\b|hasł|\bpin\b|cvv|cvc|numer karty|dane karty)"
_GIVE_PL = r"(podaj|podać|wpisz|wyślij|prześlij|przekaż|potwierdź|potwierdzić|zweryfikuj)"
_GIVE = r"(повідом|назв|надішл|відправ|введ|продикт|підтверд|скажіть|скажи|сообщ|назов|отправ|введит|send|tell|enter|confirm|share|verify|reply with|envia|enviame|introduce|introduzca|dinos|dime|confirma|confirme|facilit)"  # noqa: E501

# (id, pattern); the order is the order in the answer, the gravest first.
_SIGNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    (
        "code",
        _rx(
            _GIVE + r"[^.!?\n]{0,50}" + _SECRET,
            _SECRET + r"[^.!?\n]{0,50}" + _GIVE,
            r"(номер|реквізит|дані|данные)[^.!?\n]{0,20}(картк|карт[ыу])",
            r"\bcard (number|details)\b",
            r"(numero|datos) de (la |tu |su )?tarjeta",
            _GIVE_PL + r"[^.!?\n]{0,50}" + _SECRET_PL,
            _SECRET_PL + r"[^.!?\n]{0,50}" + _GIVE_PL,
        ),
    ),
    (
        "remote",
        _rx(
            r"any ?desk|team ?viewer|rust ?desk|quick ?support|anyviewer|ultraviewer",
            r"віддален\w{0,30} (доступ|керуван)|удаленн\w{0,30} доступ|remote (access|control)|"
            r"acceso remoto",
            r"zdaln\w{0,30} (dostęp|pulpit)",
            r"(вірус|вирус|virus)[^\n]{0,120}(подзвон|зателефон|позвон|call|llam)",
        ),
    ),
    (
        "relative",
        _rx(
            r"(мам|тат|бабус|дідус)\w{0,30}[^\n]{0,80}(новий номер|це я|телефон (розбив|зламав|"
            r"украл))",
            r"(мой|мій) (новий|новый) номер|це мій новий номер",
            r"\b(hi|hello|hey)? ?(mum|mom|dad|grandma|grandpa)\b[^\n]{0,80}\b(new number|broke|"
            r"lost my phone|it'?s me)",
            r"\b(mama|papa|abuela|abuelo)\b[^\n]{0,80}(nuevo numero|soy yo|se me ha roto)",
            r"(потрапив|потрапила|попал|попала) (в|у) (біду|аварію|дтп|беду)",
            r"\b(mamo|tato|babciu|dziadku)\b[^\n]{0,80}(nowy numer|to ja|zepsuł|zgubił)",
        ),
    ),
    (
        "money",
        _rx(
            r"(переказ|перекаж|перерахуй|скинь|оплат|сплат|внесіть|переведи|перевод|оплатит)"
            r"\w{0,30}[^.!?\n]{0,60}(грош|гривн|грн|кошт|суму|мит|комісі|деньг|сумм|€|\$|eur|uah)",
            r"(грош|гривн|грн|деньг)\w{0,30}[^.!?\n]{0,30}(на картк|на карту)",
            r"\b(send|transfer|wire|pay)\b[^.!?\n]{0,60}(money|fee|[$€£]|\beur\b|\busd\b)",
            r"\b(paga|pague|abona|abone|transfiere|ingresa|haz)\b[^.!?\n]{0,60}(dinero|tasa|"
            r"importe|€|euros|bizum|transferencia)",
            r"\b(przelej|wpłać|zapłać|dopłać|opłać|prześlij)\w{0,30}[^.!?\n]{0,60}(zł|pln|pieniądz|"
            r"dopłat|opłat|blik|bezpieczne konto)",
            r"bezpieczn\w{0,30} konto|kod blik",
            r"gift ?cards?|подарунков\w{0,30} (карт|сертифікат)|tarjetas? regalo",
            r"bitcoin|біткоін|биткоин|\busdt\b|криптовалют|criptomoneda",
        ),
    ),
    (
        "threat",
        _rx(
            r"(заблок|призупин|арешт|блокуван)\w{0,30}",
            r"(штраф|судов\w{0,30} справ|кримінальн\w{0,30} справ|уголовн\w{0,30} дел)",
            r"(account|card)[^.!?\n]{0,40}(blocked|suspended|locked|closed)",
            r"\b(arrest warrant|legal action|you will be fined)\b",
            r"(cuenta|tarjeta)[^.!?\n]{0,40}(bloquead|suspendid|cancelad)|\bmulta\b|embargo",
            r"zablokowan|zablokujemy|zawieszon\w{0,30} konto|komornik|egzekucj|grzywn|"
            r"wstrzyman\w{0,30} "
            r"(paczk|przesyłk)|(paczk|przesyłk)\w{0,30} (została )?wstrzyman",
        ),
    ),
    (
        "prize",
        _rx(
            r"(ви|ти) (виграл|отримали приз)|вы выиграли|спадщин|наследств",
            r"(виплат|компенсаці|допомог)\w{0,30}[^.!?\n]{0,40}(оформ|отрима|перейдіть|"
            r"за посиланням)",
            r"\b(you('ve| have)? won|claim your (prize|refund)|inheritance|lottery)\b",
            r"\b(has ganado|ha ganado|premio|herencia|reembolso pendiente)\b",
            r"\b(wygrałeś|wygrałaś|nagrod[aęy]|spadek|zwrot podatku)\b",
        ),
    ),
    (
        "secrecy",
        _rx(
            r"нікому не (кажи|кажіть|розповідай|говори)(?![^.!?\n]{0,30}(код|парол|пін))",
            r"никому не (говори|рассказывай)(?![^.!?\n]{0,30}(код|парол|пин))",
            r"(don't|do not) tell (anyone|anybody|mum|mom|dad)"
            r"(?![^.!?\n]{0,30}(code|password|pin))",
            r"нікому не повідомляйте[^.!?\n]{0,10}про (це|цей|цю)(?![^.!?\n]{0,15}(код|парол|пін))",
            r"(don't|do not) (discuss|mention) this (message|letter|call)",
            r"no (comente|hable de) (este|esta) (mensaje|carta|llamada)",
            r"no (se lo )?(digas|cuentes) a nadie(?![^.!?\n]{0,30}(codigo|clave|contrasena))",
        ),
    ),
    (
        "urgency",
        _rx(
            r"терміново|негайно|срочно|немедленно|протягом \d+ (год|хв)|в течение \d+",
            r"\b(urgent(ly)?|immediately|right now|act now|within \d+ (hours?|minutes?))\b",
            r"\b(urgente(mente)?|inmediatamente|ahora mismo|en \d+ horas)\b",
            r"\b(pilne|pilnie|natychmiast|jeszcze dziś|dziś zostanie|w ciągu \d+ (godzin|minut))",
        ),
    ),
)

_SENTENCE_END = re.compile(r"[.!?\n]")


class _Chain:
    """Words that come one after another, each within a few characters of the last.

    The same as one regex with bounded gaps between the words, but each word is
    searched once: such a regex takes minutes on a long hostile message.
    """

    def __init__(self, first: re.Pattern[str], *rest: tuple[re.Pattern[str], int, bool]) -> None:
        self.first = first
        self.rest = rest

    def search(self, text: str) -> bool:
        ends = [m.end() for m in self.first.finditer(text)]
        for pattern, gap, same_sentence in self.rest:
            found: list[int] = []
            for m in pattern.finditer(text) if ends else ():
                # The nearest end before the word gives the shortest gap.
                at = bisect_right(ends, m.start()) - 1
                if at < 0 or m.start() - ends[at] > gap:
                    continue
                if same_sentence and _SENTENCE_END.search(text, ends[at], m.start()):
                    continue
                found.append(m.end())
            ends = found
        return bool(ends)


_DEPOSIT = r"(завдат|застав|fianza|\bsenal\b|zadatek|kaucj)"
_UNSEEN = (
    r"(без огляду|огляд неможлив|за кордон|ключі (поштою|кур)|"
    r"sin (necesidad de )?(visita|verlo)|no es posible visitar|en el extranjero|"
    r"bez ogladania|obejrzenie nie jest mozliwe|za granica)"
)
_GET_BACK = r"(поверн|відшкод|devolv|recuper|odzysk)"
_PAY_FIRST = r"(сплат|внес|депозит|збір|внесок|ingres|abon|deposit|tasa|wpła|wplac|kaucj|oplat)"

# D361: further strong signs, each a request or a lure that honest messages
# rarely contain. They are listed after the signs above, in the answer's order.
_SIGNS_D361: tuple[tuple[str, re.Pattern[str] | _Chain], ...] = (
    (
        "code",
        _rx(
            # Spanish: "reply with the code".
            r"\b(responda|responde|contesta|conteste)\b[^.!?\n]{0,40}\bcon el codigo",
            # Spanish: "tell us the code", "send me the code".
            r"\b(diganos|digame|decidnos|envieme|enviemelo|enviemela|envienos|mandeme|"
            r"mandenos|paseme|pasenos)\b[^.!?\n]{0,40}\b(codigo|clave|contrasena)",
            # A wallet's recovery phrase asked for, not warned about.
            r"(?<!не )(?<!no )(?<!nie )(?<!never )\b"
            r"(введ\w{0,30}|ввест\w{0,30}|повідом\w{0,30}|вкаж\w{0,30}|"
            r"надішл\w{0,30}|напиш\w{0,30}|introduce|introduzca|indique|indiquenos|escriba|escribe|"
            r"facilite|facilitenos|wpisz|podaj|wpisac|podac|enter|type|provide)\b"
            r"[^.!?\n]{0,40}(фраз\w{0,30} (відновлення|відновленн|віднови)|слів відновлення|"
            r"секретн\w{0,30} фраз|seed|recovery phrase|frase (de recuperacion|secreta)|"
            r"palabras de recuperacion|(fraz|słow)\w{0,30} odzyskiwania|tajn\w{0,30} fraz|"
            r"fraz\w{0,30} seed)",
        ),
    ),
    (
        "money",
        _rx(
            # Polish gift cards.
            r"\bkup\w{0,30}[^.!?\n]{0,50}(\bkart\w{0,30} podarunkow|\bpodarunkow\w{0,30} kart)",
            # Amounts in words of the currency, and more verbs of sending.
            r"(переказ|перекаж|перерахуй|скинь|оплат|сплат|внесіть|переведи|надішл|надісл|"
            r"відправ)\w{0,30}[^.!?\n]{0,60}(євро|евро|долар|злотих|злоті)",
            r"\b(envia|envias|enviame|enviale|enviales|envien|manda|mandame|mandale|"
            r"mandales|manden|transfiera|transfieran|transferid|ingrese|ingresen|paguen|"
            r"abonen)\b[^.!?\n]{0,60}(dinero|tasa|importe|comision|€|euros?\b)",
            r"\b(wyslij|wyslijcie|przeslijcie|przelejcie)\b[^.!?\n]{0,60}(euro\b|€|zł|pln|"
            r"pieniądz|pieniedz)",
            r"\b(przelej|wpłać|wplac|zapłać|zaplac|dopłać|doplac|opłać|oplac|prześlij|przeslij)"
            r"\w{0,30}[^.!?\n]{0,60}(euro\b|€)",
            # A donation or payment to a private card.
            r"(особист|приватн|личн)\w{0,30} (картк|карт[уы])|\btarjeta personal|"
            r"\bcuenta personal|prywatn\w{0,30} (kart|konto)",
            # Investment with no risk or a guaranteed profit.
            r"(ризик\w{0,30} (немає|нема|відсутн)|без (жодного |будь-якого )?ризику|"
            r"гарантован\w{0,30} (прибуток|дохід|прибутков)|"
            r"(no hay|sin) (ningun )?riesgo|riesgo cero|beneficio garantizado|"
            r"ganancia garantizada|zero ryzyka|bez (zadnego )?ryzyka|gwarantowan\w{0,30} zysk|"
            r"(no|zero) risk|risk[- ]free|guaranteed (profit|returns?))",
        ),
    ),
    # A job that receives money and sends it on.
    (
        "money",
        _Chain(
            _rx(r"(отримув|отримай|прийм|принима)"),
            (_rx(r"(переказ|грош|кошт|платеж)"), 60, True),
            (_rx(r"(далі|пересил|перешл|відправля\w{0,30} їх|надсила\w{0,30} їх)"), 80, True),
        ),
    ),
    (
        "money",
        _Chain(
            _rx(r"recib"),
            (_rx(r"(transferenc|dinero|pagos)"), 60, True),
            (_rx(r"(reenvi|enviar\w{0,30} (el mismo dia|mas adelante)|adelante)"), 80, True),
        ),
    ),
    (
        "money",
        _Chain(
            _rx(r"(przyjm|otrzym)"),
            (_rx(r"(przelew|pieniądz|pieniedz|platnos)"), 60, True),
            (_rx(r"(dalej|przesyl)"), 80, True),
        ),
    ),
    # Rent paid in advance to somebody who cannot show the flat.
    ("money", _Chain(_rx(_DEPOSIT), (_rx(_UNSEEN), 160, False))),
    ("money", _Chain(_rx(_UNSEEN), (_rx(_DEPOSIT), 160, False))),
    # A subscription said to have been renewed, with a way to "cancel" or a number to call.
    (
        "money",
        _Chain(
            _rx(
                r"(підписк\w{0,30}[^.!?\n]{0,40}продовжен|продовжен\w{0,30}[^.!?\n]{0,20}підписк|"
                r"suscripcion[^.!?\n]{0,40}renovad|renovad\w{0,30}[^.!?\n]{0,20}suscripcion|"
                r"subskrypcj\w{0,30}[^.!?\n]{0,40}(przedłużon|odnowion)|"
                r"(przedłużon|odnowion)\w{0,30}[^.!?\n]{0,20}subskrypcj)",
            ),
            (
                _rx(
                    r"(?:(?:скасуй|отмен|cancel[ae]\b|cancelen|anuluj)(?![^.!?\n]{0,60}"
                    r"(налаштуванн|настройк|ajustes|configuración|configuracion|ustawieni))|"
                    r"зателефон|подзвон|позвон|дзвон|llam[ae]\b|llamen|zadzwon)",
                ),
                200,
                False,
            ),
        ),
    ),
    # Money paid up front to get lost money back.
    (
        "money",
        _Chain(
            _rx(r"(шахра|estafa|oszust)"),
            (_rx(_GET_BACK + r"|zwroc"), 80, True),
            (_rx(_PAY_FIRST), 280, False),
        ),
    ),
    (
        "money",
        _Chain(
            _rx(r"(шахра|estafa|oszust)"),
            (_rx(_GET_BACK), 120, False),
            (_rx(_PAY_FIRST), 200, False),
        ),
    ),
    # A loan or credit granted, with a fee, deposit or insurance to pay first.
    (
        "money",
        _Chain(
            _rx(r"(позик|кредит|prestamo|pozyczk|kredyt|\bloan)"),
            (
                _rx(
                    r"(сплат|оплат|перекаж|внес|pag|abon|transfer|ingres|przelej|wpła|wplac|zapła)",
                ),
                120,
                False,
            ),
            (
                _rx(
                    r"(внесок|комісі|збір|депозит|завдат|comision|tasa|seguro|fianza|prowizj|"
                    r"opłat|oplat|kaucj|ubezpiecz|fee|deposit)",
                ),
                40,
                True,
            ),
        ),
    ),
    # Bank details said to have changed, and payment asked to the new ones.
    (
        "invoice",
        _Chain(
            _rx(
                r"(реквізит\w{0,30}[^.!?\n]{0,30}змінил|"
                r"змінил\w{0,30}[^.!?\n]{0,40}(реквізит|рахунок)|"
                r"номер\w{0,30} (нашого |мого )?рахунку змінився|"
                r"(datos bancarios|numero de cuenta|cuenta bancaria)[^.!?\n]{0,30}"
                r"(han cambiado|ha cambiado|cambiaron|cambio)|"
                r"(dane bankowe|numer\w{0,30} (naszego )?rachunku|rachunek)[^.!?\n]{0,30}"
                r"(sie zmienił|zmieniły)|"
                r"zmienił\w{0,30} sie[^.!?\n]{0,30}(dane bankowe|numer))",
            ),
            (
                _rx(
                    r"(нов\w{0,30} (рахунок|реквізит)|nuev\w{0,30} (cuenta|datos)|"
                    r"now\w{0,30} (konto|dane|rachunek))",
                ),
                200,
                False,
            ),
        ),
    ),
    # The mailbox will be deleted unless the person signs in through a link.
    (
        "mailbox",
        _Chain(
            _rx(r"(скриньк|buzon|skrzynk)"),
            (_rx(r"(видален|видалит|elimin|usun|wygas|caduc|закінч)"), 160, False),
            (
                _rx(
                    r"(увійд|війдіть|увійти|підтверд|inicie sesion|iniciar sesion|inicie|"
                    r"zaloguj|potwierdz|verifique|confirm)",
                ),
                160,
                False,
            ),
            (_rx(r"https?://"), 110, False),
        ),
    ),
    (
        "program",
        _rx(
            # A link to a program file.
            r"https?://[^\s<>\"']{1,300}\.(exe|scr|bat|cmd|msi|apk|jar|vbs|ps1)"
            r"(?![\w])(?!\.[a-z])",
        ),
    ),
)

# D362: honest messages that the rules above read as a scam.

# "Код підтвердження", "código de confirmación", "kod potwierdzający": the noun
# names the code; it does not ask for it. The verb "підтвердіть" stays a request.
_CODE_NOUNS = (
    (_rx(r"\bкод(?:у|ом|і)?\s+підтвердженн\w*"), " код "),
    (_rx(r"\bcodigo\s+de\s+confirmacion\w*"), " codigo "),
    (_rx(r"\bkod(?:u|em|zie)?\s+(?:potwierdzajac\w*|potwierdzeni\w*)"), " kod "),
    (_rx(r"\bconfirmation\s+code\b"), " code "),
)

# A story about a film, a series or a book: what its characters did is not a
# request to the reader.
_STORY = _rx(
    r"\b(фільм|фільму|фільмі|серіал|серіалу|серіалі|книжк|книг|роман|вистав|п'єс|"
    r"pelicul|serie|series|libro|novela|obra de teatro|film|serial|ksiazk|ksiazk|"
    r"powiesc|movie|book|novel)\w*",
)

_FRAUD = _rx(r"(шахра|аферист|махі|мошенн|estaf|timo|oszus|fraud|scam)")

# Somebody reports what fraudsters do, and does not ask the reader for anything.
_REPORTED = _rx(
    r"\b(шахра|аферист|махі|мошенн|estafa|estafador|timador|oszus|oszust)\w*",
    r"\b(ходять|розсилають|надсилають|з'явилися|з’явилися|появились|circulan|envian|mandan|"
    r"aparecen|kraza|krąża|rozsylaja|wysylaja|wysyłaja|pojawily|pojawiły)\b"
    r"[^.!?\n]{0,20}\b(sms|смс|лист|повідомленн|mensaje|correo|wiadomos)",
)

# The reader is told not to do what the fraudsters ask, or that the sender never asks.
_ADVISES = _rx(
    r"\bне\s+(робіть|роби|переходьте|переходь|відкривайте|відкривай|вводьте|вводь|"
    r"повідомляйте|переказуйте|переказуй|надсилайте|платіть|плати|довіряйте)\b",
    r"\b(ніколи|никогда) не (просимо|просить|питаємо|питає|просим)\b",
    r"\bno\s+(lo\s+|la\s+)?(haga|hagas|hagan|abra|abras|abran|introduzca|introduzcas|"
    r"introduzcan|comparta|compartas|envie|envies|pague|pagues|confie|confies)\b",
    r"\bnunca (pedimos|pide|solicitamos|llamamos)\b",
    r"\bnie\s+(rób|rob|róbcie|przechodź|przechodz|klikaj|otwieraj|podawaj|wpisuj|"
    r"wysyłaj|wysylaj|płać|plac|ufaj)\b",
    r"\bnigdy nie (prosimy|prosi|dzwonimy)\b",
    r"\b(don't|do not|never)\s+(do|click|open|share|enter|pay|trust)\b",
)

# A link or an address to write to: a warning does not send the reader anywhere.
_SENDS_SOMEWHERE = re.compile(r"https?://|www\.|\.(?:com|net|org|example|invalid)\b|@")

# A request to the reader in the imperative: such a sentence is never blanked.
_ASKS = _rx(
    r"(?<!не )(?<!no )(?<!nie )\b(перекажи|перекажіть|перекаж|сплати|сплатіть|сплатіт|"
    r"оплати|оплатіть|надішли|надішліть|надішліт|скинь|скиньте|перешли|перешліть|введи|"
    r"введіть|введіт|назви|назвіть|назвіт|повідом|повідомте|продиктуй|продиктуйте|"
    r"перейди|перейдіть|перейдіт)\b",
    r"(?<!no )\b(transfiere|transfiera|transfieran|paga|pague|paguen|pague|envia|envía|"
    r"envie|envíe|enviame|envíame|envieme|envíeme|manda|mande|mandame|mándame|mandeme|"
    r"mándeme|diganos|díganos|digame|dígame|dinos|dime|introduce|introduzca|ingresa|"
    r"abona|abone)\b",
    r"(?<!nie )\b(przelej|przelejcie|zapłać|zaplac|zapłaćcie|wpłać|wplac|opłać|oplac|"
    r"wyślij|wyslij|wyślijcie|prześlij|przeslij|podaj|podajcie|wpisz|wpiszcie|przejdź|"
    r"przejdz)\b",
    r"\b(send|transfer|pay|tell|give|enter)\b",
)

_SENTENCE = re.compile(r"[^.!?\n]+[.!?]*")


def _honest_context(folded: str, warned: str | None = None) -> str:
    """Blank sentences that tell a story or repeat a fraudster's request as a warning.

    A reported request is blanked only when the same message warns the reader
    and does not point anywhere (no link, no address). Otherwise a fraudster
    could hide a request behind the words of a warning.
    """
    for pattern, keep in _CODE_NOUNS:
        folded = pattern.sub(keep, folded)
    # `warned` is the text before the warning sentences were blanked: the
    # advice itself ("never share", "nie podawaj") is one of the cues.
    cues = folded if warned is None else warned
    story = bool(_STORY.search(cues) and _FRAUD.search(cues))
    warning = (
        bool(_ADVISES.search(cues) or _WARNS.search(cues))
        and bool(_REPORTED.search(cues))
        and not _SENDS_SOMEWHERE.search(cues)
    )
    if warning:
        folded = _DONT.sub(" ", folded)
    if not story and not warning:
        return folded
    out = []
    last = 0
    for m in _SENTENCE.finditer(folded):
        sentence = m.group(0)
        linked = bool(_SENDS_SOMEWHERE.search(sentence) or _ASKS.search(sentence))
        drop = not linked and (
            (story and _STORY.search(sentence)) or (warning and _REPORTED.search(sentence))
        )
        if story and not drop and not linked and _PAST_TALE.search(sentence):
            drop = True
        if drop:
            out.append(folded[last : m.start()])
            out.append(" " * len(sentence))
            last = m.end()
    out.append(folded[last:])
    return "".join(out)


# "не вводьте дані картки", "no introduzca los datos de su tarjeta": advice, not a request.
_DONT = _rx(
    r"\bне\s+(вводьте|вводь|переходьте|переходь|відкривайте|відкривай|повідомляйте|"
    r"називайте|кажіть)\b(?:(?!\b(?:а|але|проте|pero|sino|ale|but)\b)[^.!?,;:\n])*",
    r"\bno\s+(introduzca|introduzcas|introduzcan|abra|abras|abran|comparta|compartan|"
    r"facilite|faciliten)\b(?:(?!\b(?:а|але|проте|pero|sino|ale|but)\b)[^.!?,;:\n])*",
    r"\bnie\s+(podawaj|podawajcie|wpisuj|wpisujcie|przechodź|przechodz|klikaj|otwieraj)\b"
    r"(?:(?!\b(?:а|але|проте|pero|sino|ale|but)\b)[^.!?,;:\n])*",
)

# In a story, the next sentence tells what the character did.
_PAST_TALE = _rx(
    r"(?:\b(там|він|вона|герой|героїня|персонаж|alli|el|ella|protagonista|tam|on|ona|"
    r"bohater|bohaterka)\b[^.!?\n]{0,60})?\b(змушува|просив|просила|вмовля|казав|казала|"
    r"переконува|намовля|obligaba|pedia|convencia|hacia|kazal|kazał|prosil|prosił|namawial|"
    r"namawiał)\w*",
)


# Signs that alone are ordinary (real letters are urgent too).
_WEAK = frozenset({"urgency", "threat"})

# One label has no dot, so a long run of "a." cannot make the search backtrack for ever.
_LABEL = r"[^\s/?#:<>\"'()\[\].,;!]{1,63}"
_URL = re.compile(
    r"(?<![^\s/<(\[\"'«:])(?:(?P<scheme>https?)://)?"
    rf"(?P<host>(?:{_LABEL}\.){{1,20}}{_LABEL})"
    r"(?P<rest>[/?#:][^\s<>\"']{0,2000})?",
    re.IGNORECASE,
)
# Without "http://" only these endings make a host: "file.pdf" and "e.g" are not.
_TLDS = frozenset(
    {
        "app",
        "biz",
        "cc",
        "cf",
        "cfd",
        "click",
        "club",
        "co",
        "com",
        "cz",
        "de",
        "dev",
        "es",
        "eu",
        "fr",
        "ga",
        "gq",
        "icu",
        "info",
        "io",
        "it",
        "link",
        "live",
        "lt",
        "me",
        "ml",
        "net",
        "online",
        "org",
        "pl",
        "pt",
        "ro",
        "ru",
        "sbs",
        "shop",
        "site",
        "tk",
        "top",
        "ua",
        "uk",
        "us",
        "vip",
        "xyz",
    }
)
_SHORTENERS = frozenset(
    {
        "bit.ly",
        "buff.ly",
        "clck.ru",
        "cutt.ly",
        "goo.gl",
        "is.gd",
        "ow.ly",
        "rb.gy",
        "surl.li",
        "t.co",
        "tinyurl.com",
    }
)
# A name, and the only domains of it that Gloxi knows. Not a list of banks: a
# host that carries the name and is none of these "only looks like" it.
_BRANDS: dict[str, tuple[str, ...]] = {
    "privatbank": ("privatbank.ua",),
    "privat24": ("privat24.ua", "privatbank.ua"),
    "monobank": ("monobank.ua",),
    "oschadbank": ("oschadbank.ua",),
    "novaposhta": ("novaposhta.ua", "novapost.com"),
    "ukrposhta": ("ukrposhta.ua",),
    "diia": ("diia.gov.ua",),
    "correos": ("correos.es", "correos.com"),
    "caixabank": ("caixabank.es", "caixabank.com"),
    "bbva": ("bbva.es", "bbva.com"),
    "santander": ("santander.es", "santander.com", "bancosantander.es"),
    "paypal": ("paypal.com", "paypal.me"),
    "amazon": ("amazon.com", "amazon.es", "amazon.de", "amazon.co.uk", "amazon.fr", "amazon.it"),
    "apple": ("apple.com",),
    "google": ("google.com", "google.es", "google.com.ua"),
    "microsoft": ("microsoft.com",),
    "netflix": ("netflix.com",),
    "dhl": ("dhl.com", "dhl.es", "dhl.de", "dhl.ua"),
}


@dataclass(frozen=True)
class Link:
    host: str
    why: str  # "brand" | "ip" | "disguised" | "short" | "other"


@dataclass(frozen=True)
class Found:
    signs: tuple[str, ...]
    links: tuple[Link, ...]

    @property
    def bad_links(self) -> tuple[Link, ...]:
        return tuple(link for link in self.links if link.why != "other")


def _is_ip(host: str) -> bool:
    try:
        ipaddress.ip_address(host)
    except ValueError:
        return False
    return True


def _why_link(authority: str, host: str) -> str:
    if "@" in authority:
        return "disguised"
    if _is_ip(host):
        return "ip"
    labels = host.split(".")
    if any(label.startswith("xn--") for label in labels):
        return "disguised"
    # Latin and Cyrillic (or Greek) letters in one label: a look-alike.
    for label in labels:
        if re.search(r"[a-z]", label) and re.search(r"[\u0370-\u04ff]", label):
            return "disguised"
    if host in _SHORTENERS:
        return "short"
    words = set(re.split(r"[.-]", host))
    for brand, domains in _BRANDS.items():
        if brand in words and not any(host == d or host.endswith("." + d) for d in domains):
            return "brand"
    return "other"


def links(text: str) -> tuple[Link, ...]:
    """Each host named in ``text`` once; nothing is opened."""
    found: dict[str, Link] = {}
    for match in _URL.finditer(text):
        authority = match["host"]
        host = authority.rsplit("@", 1)[-1].lower().strip(".-")
        ending = host.rsplit(".", 1)[-1]
        if not match["scheme"]:
            if "@" in authority:
                continue  # an e-mail address
            if ending not in _TLDS and not _is_ip(host):
                continue
        why = _why_link(authority, host)
        if host and host not in found:
            found[host] = Link(host, why)
    return tuple(found.values())


def check(text: str) -> Found:
    text = text[:MAX_TEXT]
    plain = _fold(plain_line(text))
    folded = _honest_context(_WARNS.sub(" ", plain), plain)
    signs = tuple(
        dict.fromkeys(name for name, pattern in (*_SIGNS, *_SIGNS_D361) if pattern.search(folded))
    )
    return Found(signs, links(text))


def _split(text: str) -> tuple[str, str] | None:
    """(the question, the message around it), or None when nothing asks."""
    text = text[:MAX_TEXT].strip()
    for line in re.finditer(r"[^\n]+", text):
        near = line.start() < ASK_WINDOW or line.end() > len(text) - ASK_WINDOW
        if not near:
            continue
        # A sentence, or what stands before a colon or a quote.
        for part in re.finditer(r"[^.?!:«\"\n]+[.?!:]*", line.group()):
            start, end = line.start() + part.start(), line.start() + part.end()
            if (start < ASK_WINDOW or end > len(text) - ASK_WINDOW) and _ASK.search(
                _fold(part.group())
            ):
                return part.group(), f"{text[:start]} {text[end:]}".strip(" \n«»\"'")
    return None


def wants(text: str) -> bool:
    """Whether the message asks about a pasted message, or only asks."""
    split = _split(text)
    if split is None:
        return False
    question, message = split
    if len(message) >= MIN_MESSAGE:
        # One running sentence is a question about scams, not a paste.
        return (
            "\n" in text.strip() or question.rstrip().endswith((":", "?")) or bool(links(message))
        )
    # No paste: only a short question, to be answered with "paste it here".
    return len(question) < 80 and (question.rstrip().endswith("?") or len(question) < 40)


SAY: dict[str, dict[str, str]] = {
    "uk": {
        "paste": "Встав сюди сам текст листа чи повідомлення разом із запитанням — я перевірю.",
        "head": "Це схоже на шахрайство. Ось чому:",
        "some": "Є на що зважити:",
        "none": "Явних ознак шахрайства я не знайшла. Це не означає, що повідомлення безпечне.",
        "code": "Просять код, пароль або дані картки. Банк і пошта так не роблять.",
        "remote": "Просять поставити програму віддаленого доступу або подзвонити через «вірус».",
        "relative": "Хтось називає себе рідним із новим номером чи в біді.",
        "money": "Просять гроші, оплату, подарункові картки чи криптовалюту.",
        "threat": "Лякають блокуванням, штрафом чи судом.",
        "prize": "Обіцяють виграш, виплату чи спадщину.",
        "secrecy": "Просять нікому не казати.",
        "urgency": "Квапить: треба зробити негайно.",
        "invoice": "Кажуть, що банківські реквізити змінилися, і просять платити на нові.",
        "mailbox": "Лякають, що пошту видалять, і дають посилання для входу.",
        "program": "Посилання веде на файл програми, який може бути шкідливим.",
        "brand": "Адреса {host} лише схожа на відому: серед знаних мені адрес її немає.",
        "ip": "Замість назви сайту — числа: {host}.",
        "disguised": "Адреса {host} замаскована під іншу.",
        "short": "Коротке посилання {host} ховає, куди воно веде.",
        "other": "У повідомленні є адреса: {host}. Я її не відкривала.",
        "advice": "Не натискай посилань, нікому не кажи кодів і паролів, не переказуй грошей. "
        "Зателефонуй рідним, у банк чи пошту сам — за номером, який уже знаєш, а не з "
        "повідомлення. Якщо код уже названо чи гроші надіслано, одразу дзвони в банк "
        "(номер є на картці).",
    },
    "en": {
        "paste": "Paste the text of the message here with your question and I will check it.",
        "head": "This looks like a scam. Here is why:",
        "some": "Things to weigh:",
        "none": "I found no clear sign of a scam. That does not mean the message is safe.",
        "code": "It asks for a code, a password or card details. Banks and post offices do not.",
        "remote": "It asks you to install a remote access program or to call about a “virus”.",
        "relative": "Somebody claims to be family, with a new number or in trouble.",
        "money": "It asks for money, a payment, gift cards or cryptocurrency.",
        "threat": "It threatens with blocking, a fine or a court.",
        "prize": "It promises a prize, a payout or an inheritance.",
        "secrecy": "It asks you to tell nobody.",
        "urgency": "It rushes you to act at once.",
        "invoice": "It says the bank details have changed and asks you to pay to the new ones.",
        "mailbox": "It threatens that your mail will be deleted and gives a link to sign in.",
        "program": "The link leads to a program file, which may be harmful.",
        "brand": "The address {host} only looks like a known one: it is none of those I know.",
        "ip": "Numbers instead of a site name: {host}.",
        "disguised": "The address {host} is disguised as another one.",
        "short": "The short link {host} hides where it leads.",
        "other": "The message names an address: {host}. I did not open it.",
        "advice": "Do not open its links, tell nobody your codes or passwords, send no money. "
        "Call your family, bank or post office yourself, on a number you already know, not one "
        "from the message. If you have already given a code or sent money, call your bank at "
        "once (the number is on your card).",
    },
    "pl": {
        "paste": "Wklej tu treść wiadomości razem z pytaniem, a ją sprawdzę.",
        "head": "To wygląda na oszustwo. Dlaczego:",
        "some": "Warto wziąć pod uwagę:",
        "none": "Nie widzę wyraźnych oznak oszustwa. To nie znaczy, że wiadomość jest bezpieczna.",
        "code": "Proszą o kod, hasło lub dane karty. Bank i poczta tak nie robią.",
        "remote": "Proszą o instalację programu zdalnego dostępu lub telefon w sprawie „wirusa”.",
        "relative": "Ktoś podaje się za bliską osobę z nowym numerem lub w kłopotach.",
        "money": "Proszą o pieniądze, opłatę, karty podarunkowe lub kryptowaluty.",
        "threat": "Straszą blokadą, karą lub egzekucją.",
        "prize": "Obiecują wygraną, zwrot lub spadek.",
        "secrecy": "Proszą, by nikomu nie mówić.",
        "urgency": "Ponaglają, by działać natychmiast.",
        "invoice": "Twierdzi, że dane bankowe się zmieniły, i prosi o płatność na nowe.",
        "mailbox": "Grozi usunięciem poczty i podaje link do logowania.",
        "program": "Link prowadzi do pliku programu, który może być szkodliwy.",
        "brand": "Adres {host} tylko przypomina znany: nie ma go wśród tych, które znam.",
        "ip": "Liczby zamiast nazwy strony: {host}.",
        "disguised": "Adres {host} jest przebrany za inny.",
        "short": "Krótki link {host} ukrywa, dokąd prowadzi.",
        "other": "Wiadomość wymienia adres: {host}. Nie otwierałam go.",
        "advice": "Nie otwieraj linków, nie podawaj kodów ani haseł, nie wysyłaj pieniędzy. Sam "
        "zadzwoń do rodziny, banku lub poczty pod numer, który już znasz, a nie z wiadomości. "
        "Jeśli kod już podany lub pieniądze wysłane, od razu dzwoń do banku (numer jest na "
        "karcie).",
    },
    "es": {
        "paste": "Pega aquí el texto del mensaje junto con tu pregunta y lo reviso.",
        "head": "Esto parece una estafa. Por qué:",
        "some": "Cosas a tener en cuenta:",
        "none": "No he encontrado señales claras de estafa. Eso no significa que sea seguro.",
        "code": "Piden un código, una contraseña o datos de la tarjeta. Un banco no lo hace.",
        "remote": "Piden instalar un programa de acceso remoto o llamar por un «virus».",
        "relative": "Alguien dice ser un familiar, con número nuevo o en apuros.",
        "money": "Piden dinero, un pago, tarjetas regalo o criptomonedas.",
        "threat": "Amenazan con un bloqueo, una multa o un juicio.",
        "prize": "Prometen un premio, un reembolso o una herencia.",
        "secrecy": "Piden que no se lo cuentes a nadie.",
        "urgency": "Meten prisa para que actúes ya.",
        "invoice": "Dice que los datos bancarios han cambiado y pide pagar en los nuevos.",
        "mailbox": "Amenaza con borrar tu correo y da un enlace para iniciar sesión.",
        "program": "El enlace lleva a un archivo de programa, que puede ser dañino.",
        "brand": "La dirección {host} solo se parece a una conocida: no es ninguna de las que "
        "conozco.",
        "ip": "Números en lugar del nombre del sitio: {host}.",
        "disguised": "La dirección {host} está disfrazada de otra.",
        "short": "El enlace corto {host} oculta adónde lleva.",
        "other": "El mensaje nombra una dirección: {host}. No la he abierto.",
        "advice": "No abras sus enlaces, no des códigos ni contraseñas, no envíes dinero. Llama "
        "tú a tu familia, banco o a Correos a un número que ya conozcas, no al del mensaje. Si "
        "ya has dado un código o enviado dinero, llama enseguida a tu banco (el número está en "
        "la tarjeta).",
    },
}


def _shown(host: str) -> str:
    """A host that cannot be clicked by accident: ``example[.]com``."""
    host = plain_line(host).replace("`", "")[:MAX_HOST]
    return "`" + host.replace(".", "[.]") + "`"


def language(text: str, fallback: str | None) -> str:
    """The language of the person's question, not of the pasted message."""
    split = _split(text)
    question = _fold(split[0] if split else text[:ASK_WINDOW])
    if re.search(r"[\u0400-\u04ff]", question):
        return "uk"
    spanish = _fold(r"\b(es|esto|estafa|fraude|timo|mensaje|correo|revisa|comprueba)\b")
    if re.search(spanish, question) and not re.search(r"\b(is|this|check|scam)\b", question):
        return "es"
    if re.search(r"\b(is|this|it|check|scam|fraud|phishing|looks?)\b", question):
        return "en"
    return fallback if fallback in SAY else "en"


def answer(text: str, ui_lang: str | None = None) -> str:
    """The fixed answer to a message for which ``wants`` is true."""
    say = SAY[language(text, ui_lang)]
    split = _split(text)
    message = split[1] if split else ""
    if len(message) < MIN_MESSAGE:
        return say["paste"]
    found = check(message)
    reasons = [say[sign] for sign in found.signs]
    reasons += [say[x.why].format(host=_shown(x.host)) for x in found.bad_links[:MAX_HOSTS]]
    others = [x for x in found.links if x.why == "other"][:MAX_HOSTS]
    notes = [say["other"].format(host=_shown(x.host)) for x in others]
    strong = found.bad_links or set(found.signs) - _WEAK
    if strong or len(found.signs) > 1:
        head = say["head"]
    elif found.signs:
        head = say["some"]
    else:
        head = say["none"]
    lines = [f"- {line}" for line in [*reasons, *notes]]
    return "\n".join([head, *lines, "", say["advice"]])
