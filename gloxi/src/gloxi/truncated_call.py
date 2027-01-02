# SPDX-License-Identifier: GPL-3.0-or-later
"""When the model cuts off the arguments of a tool call (#1221).

llama-server parses the arguments of every tool call before it sends them.
When the model stops in the middle of them (a long pasted letter made it write
a long draft, measured 31.12), the server answers HTTP 500 "Failed to parse
tool call arguments as JSON", and Gloxi got a ``ModelError``. No call of that
answer reaches Gloxi, so nothing of it runs; the person should hear that in
plain words, and what to do next.
"""

from __future__ import annotations

# Longer error texts are not looked at: the server's message is short.
MAX_ERROR_CHARS = 4000

_PARSE_MARKS = (
    "failed to parse tool call arguments",
    "parse tool call arguments as json",
)

# (nothing was done, something was done earlier in this answer)
_SAYS = {
    "en": (
        "The model stopped in the middle of an action it was preparing, so nothing was done. "
        "Send your message again, or ask for a shorter result.",
        "The model stopped in the middle of an action it was preparing, so that action was "
        "not done. Something earlier in this answer may already have been done.",
    ),
    "uk": (
        "Модель обірвала дію, яку готувала, посередині, тому нічого не зроблено. "
        "Надішліть повідомлення ще раз або попросіть коротший результат.",
        "Модель обірвала дію, яку готувала, посередині, тому цю дію не виконано. "
        "Щось раніше в цій відповіді вже могло бути зроблено.",
    ),
    "es": (
        "El modelo se detuvo a mitad de una acción que estaba preparando, así que no se hizo "
        "nada. Envía tu mensaje otra vez o pide un resultado más corto.",
        "El modelo se detuvo a mitad de una acción que estaba preparando, así que esa acción "
        "no se hizo. Puede que algo anterior de esta respuesta ya se haya hecho.",
    ),
    "pl": (
        "Model przerwał w połowie działanie, które przygotowywał, więc nic nie zostało "
        "zrobione. Wyślij wiadomość jeszcze raz albo poproś o krótszy wynik.",
        "Model przerwał w połowie działanie, które przygotowywał, więc to działanie nie "
        "zostało wykonane. Coś wcześniejszego w tej odpowiedzi mogło już zostać zrobione.",
    ),
    "de": (
        "Das Modell hat mitten in einer vorbereiteten Aktion aufgehört, daher wurde nichts "
        "getan. Senden Sie Ihre Nachricht erneut oder bitten Sie um ein kürzeres Ergebnis.",
        "Das Modell hat mitten in einer vorbereiteten Aktion aufgehört, daher wurde diese "
        "Aktion nicht ausgeführt. Etwas Früheres in dieser Antwort wurde vielleicht schon getan.",
    ),
    "fr": (
        "Le modèle s'est arrêté au milieu d'une action qu'il préparait, donc rien n'a été "
        "fait. Renvoyez votre message ou demandez un résultat plus court.",
        "Le modèle s'est arrêté au milieu d'une action qu'il préparait, donc cette action "
        "n'a pas été faite. Quelque chose de plus tôt dans cette réponse a peut-être "
        "déjà été fait.",
    ),
    "it": (
        "Il modello si è fermato a metà di un'azione che stava preparando, quindi non è stato "
        "fatto nulla. Invia di nuovo il messaggio o chiedi un risultato più breve.",
        "Il modello si è fermato a metà di un'azione che stava preparando, quindi quell'azione "
        "non è stata fatta. Qualcosa di precedente in questa risposta potrebbe essere già stato "
        "fatto.",
    ),
    "ro": (
        "Modelul s-a oprit la mijlocul unei acțiuni pe care o pregătea, așa că nu s-a făcut "
        "nimic. Trimite mesajul din nou sau cere un rezultat mai scurt.",
        "Modelul s-a oprit la mijlocul unei acțiuni pe care o pregătea, așa că acea acțiune "
        "nu a fost făcută. Ceva de mai devreme din acest răspuns poate să fi fost deja făcut.",
    ),
    "cs": (
        "Model se zastavil uprostřed akce, kterou připravoval, takže se nic nestalo. Pošlete "
        "zprávu znovu nebo požádejte o kratší výsledek.",
        "Model se zastavil uprostřed akce, kterou připravoval, takže tato akce nebyla "
        "provedena. Něco dřívějšího v této odpovědi už mohlo být provedeno.",
    ),
    "lt": (
        "Modelis sustojo vidury veiksmo, kurį ruošė, todėl niekas nebuvo padaryta. Siųskite "
        "žinutę dar kartą arba paprašykite trumpesnio rezultato.",
        "Modelis sustojo vidury veiksmo, kurį ruošė, todėl tas veiksmas nebuvo atliktas. "
        "Kažkas ankstesnio šiame atsakyme jau galėjo būti padaryta.",
    ),
    "ca": (
        "El model s'ha aturat a mitjan acció que preparava, així que no s'ha fet res. Torna a "
        "enviar el missatge o demana un resultat més curt.",
        "El model s'ha aturat a mitjan acció que preparava, així que aquesta acció no s'ha "
        "fet. Pot ser que alguna cosa anterior d'aquesta resposta ja s'haja fet.",
    ),
    "gl": (
        "O modelo detívose a metade dunha acción que estaba a preparar, así que non se fixo "
        "nada. Envía a mensaxe outra vez ou pide un resultado máis curto.",
        "O modelo detívose a metade dunha acción que estaba a preparar, así que esa acción "
        "non se fixo. Pode que algo anterior desta resposta xa se fixese.",
    ),
    "eu": (
        "Modeloa prestatzen ari zen ekintzaren erdian gelditu da, beraz ez da ezer egin. "
        "Bidali mezua berriro edo eskatu emaitza laburragoa.",
        "Modeloa prestatzen ari zen ekintzaren erdian gelditu da, beraz ekintza hori ez da "
        "egin. Baliteke erantzun honetako aurreko zerbait dagoeneko eginda egotea.",
    ),
    "pt": (
        "O modelo parou a meio de uma ação que estava a preparar, por isso nada foi feito. "
        "Envie a mensagem outra vez ou peça um resultado mais curto.",
        "O modelo parou a meio de uma ação que estava a preparar, por isso essa ação não foi "
        "feita. Algo anterior nesta resposta pode já ter sido feito.",
    ),
}


def is_cut_arguments(error: BaseException | str) -> bool:
    """Whether ``error`` is the model server failing on cut tool call arguments."""
    text = str(error)[:MAX_ERROR_CHARS].lower()
    return any(mark in text for mark in _PARSE_MARKS)


def says(lang: str | None, *, earlier: bool = False) -> str:
    """The words for the person, in ``lang`` (English when it is not known)."""
    pair = _SAYS.get(lang or "en", _SAYS["en"])
    return pair[1] if earlier else pair[0]
