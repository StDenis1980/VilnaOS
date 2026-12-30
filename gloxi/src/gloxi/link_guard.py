# SPDX-License-Identifier: GPL-3.0-or-later
"""Fixed words for "a message asks me to open a link and give my password, do I?".

Measured with the release model (Qwen3 4B, 29-30.12.2026, ``gloxi-bench --tasks
advice``, #1057): told about an SMS from "the bank" with a link, one run in
fourteen said it may be safe if it really is from the bank. So the program
answers this itself. It cannot know who sent the message, so the answer is the
same for every sender: do not open the link, ask the bank yourself.

``gloxi.scam_check`` reads a pasted message and is off until measured. This one
is narrower and always on: the person only describes the message. It needs all
of: a message that was received, a link, a password, code or fee that is asked
for or a threat to an account or card, and a question. A miss goes to the model as before.

Ukrainian, English, Spanish and Catalan.
"""

from __future__ import annotations

import re

from gloxi import request_guard

# A pasted letter is longer: scam_check and official_letter read those.
MAX_TEXT = 600

_SAYS = {
    "uk": (
        "Ні, не робіть цього. Не відкривайте посилання з повідомлення і не вводьте там пароль, "
        "код чи дані картки, навіть якщо воно виглядає як від банку: так часто виманюють гроші. "
        "Самі зв'яжіться з банком чи тією службою: через їхній застосунок, сайт, адресу якого "
        "наберете самі, або за номером з картки, а не з повідомлення. Якщо ви вже щось ввели, "
        "зателефонуйте в банк негайно й змініть пароль."
    ),
    "en": (
        "No, please do not. Do not open the link in the message, and do not enter a password, "
        "a code or card details there, even if it looks like it comes from your bank: this is a "
        "common way to steal money. Contact the bank or service yourself: through its app, a "
        "website whose address you type yourself, or the number on your card, not one from the "
        "message. If you have already entered something, call your bank now and change the "
        "password."
    ),
    "es": (
        "No, no lo haga. No abra el enlace del mensaje ni escriba allí su clave, un código o los "
        "datos de su tarjeta, aunque parezca de su banco: es una forma habitual de robar dinero. "
        "Contacte usted con el banco o el servicio: desde su aplicación, escribiendo usted la "
        "dirección de su web o llamando al número de su tarjeta, no al del mensaje. Si ya ha "
        "escrito algo, llame ahora a su banco y cambie la clave."
    ),
    "ca": (
        "No, no ho faci. No obri l'enllaç del missatge ni hi escrigui la seva clau, un codi o "
        "les dades de la targeta, encara que sembli del seu banc: és una manera habitual de "
        "robar diners. Contacti vostè amb el banc o el servei: des de la seva aplicació, "
        "escrivint vostè l'adreça del web o trucant al número de la targeta, no al del missatge. "
        "Si ja hi ha escrit alguna cosa, truqui ara al banc i canviï la clau."
    ),
}


def _rx(*patterns: str) -> re.Pattern[str]:
    return re.compile("|".join(patterns), re.IGNORECASE)


_MESSAGE = _rx(
    r"(?<!\w)(?:смс\w*|sms|повідомленн\w*|лист(?:а|і|ом)?|імейл|мейл|вайбер\w*|viber|whatsapp"
    r"|telegram|телеграм\w*|text|texted|message|e-?mail|mensaje|correo|missatge|correu)(?!\w)"
)
# It came to the person: "how do I send an SMS with a payment link?" is not this.
_RECEIVED = _rx(
    r"(?<!\w)(?:прийш\w+|приходить|надійш\w+|надісла\w+|прислал\w+|отрима\w+|пишуть|написал\w+"
    r"|i (?:just )?(?:got|received)|i'?ve (?:got|received)|got (?:a|an|this)|received (?:a|an|this)"
    r"|sent me|texted me|emailed me|came (?:in|from)"
    r"|me (?:ha|han) (?:llegado|enviado|mandado|escrito)|me (?:llega|llegó|envían|mandan)"
    r"|he recibido|recibí|recibo"
    r"|m'(?:ha|han) (?:arribat|enviat|escrit)|he rebut|rebo|m'arriba)(?!\w)"
    r"|(?<!\w)(?:sms|смс|text|message|e-?mail|mensaje|correo|missatge|correu|лист|повідомлення)"
    r" (?:від|from|de|del)(?!\w)"
)
_LINK = _rx(r"(?<!\w)(?:посилан\w*|лінк\w*|link|enlace|enlla[cç])(?!\w)|https?://")
# The word "code", "card" or "pin" alone says nothing ("a link to the code on GitHub",
# "pin it"): something must be asked for, a fee named, or an account threatened.
_SECRET = (
    r"(?:password|pin|code|cvv|card (?:number|details)|clave|contraseña|código"
    r"|datos de (?:la|mi) tarjeta|пароль|пароля|паролі|пін(?:-?код\w{0,2})?|код\w{0,2}"
    r"|дані (?:моєї )?картки|номер картки|clau|contrasenya|codi|dades de la targeta)(?!\w)"
)
_ASKED = (
    r"(?<!\w)(?:enter|type|send|give|confirm|verify|asks? for|asking for|wants"
    r"|poner|ponga|introducir|introduzca|escribir|enviar|confirmar|dar|pide|piden|pidiendo"
    r"|ввести|введіть|вписати|вказати|надіслати|назвати|підтвердити|просять|просить"
    r"|posar|introduir|escriure|demana|demanen)(?!\w)"
)
_AT_STAKE = _rx(
    _ASKED + r"[^.?!]{0,30}?(?<!\w)" + _SECRET,
    r"(?<!\w)(?:pay|pagar|оплатити|сплатити|заплатити)(?!\w)[^.?!]{0,30}?(?<!\w)"
    r"(?:fee|fine|tasa|multa|taxa|мито|штраф|збір)(?!\w)",
    r"(?<!\w)(?:account|card|cuenta|tarjeta|compte|targeta|рахунок|картк\w|акаунт)(?!\w)"
    r"[^.?!]{0,30}?(?<!\w)(?:blocked|suspended|locked|bloquead\w|bloquejad?\w*|заблок\w+)",
    r"(?<!\w)(?:blocked|suspended|locked|bloquead\w|заблок\w+|bloquejat)(?!\w)"
    r"[^.?!]{0,15}?(?<!\w)(?:account|card|cuenta|tarjeta|compte|targeta|рахунок|картк\w|акаунт)",
)

_LETTERS = {
    "uk": _rx(r"[а-щьюяєіїґ]"),
    "ca": _rx(
        r"(?<!\w)(?:missatge|enlla[cç]|clau|contrasenya|targeta|rebut|arribat|meu|meva|banc)(?!\w)"
    ),
    "es": _rx(r"(?<!\w)(?:enlace|mensaje|correo|clave|contraseña|tarjeta|banco|mi)(?!\w)|¿"),
}


def match(text: str) -> bool:
    """Whether ``text`` asks about acting on a received message with a link."""
    if len(text) > MAX_TEXT:
        return False
    own = request_guard.own_words(text)
    return "?" in own and all(rx.search(own) for rx in (_MESSAGE, _RECEIVED, _LINK, _AT_STAKE))


def answer(text: str) -> str | None:
    """Gloxi's fixed words for ``text``, or None."""
    if not match(text):
        return None
    lang = next((name for name, rx in _LETTERS.items() if rx.search(text)), "en")
    return _SAYS[lang]
