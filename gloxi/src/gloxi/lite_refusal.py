# SPDX-License-Identifier: GPL-3.0-or-later
"""What Gloxi says when Sandro in the person's session refuses to go out to the internet (#1197).

News, web search, exchange rates and the speed test are R3. Sandro-lite runs nothing above R2
and refuses them without asking, so "no network permission or the sources do not answer" and
the model's own guess ("you did not allow it") were both wrong. The sentence is fixed; no level
or rule changes here. The system Sandro asks the person instead and never gives this refusal.
"""

from __future__ import annotations

from gloxi.tools import ToolOutcome

OPERATIONS = frozenset(
    {"news_sources", "news_headlines", "web_search", "exchange_rate", "speedtest_run"}
)

SENTENCES: dict[str, str] = {
    "uk": (
        "Sandro не дозволив цього: для дій, що виходять в інтернет, потрібен системний "
        "Sandro, а тут його немає. Назовні нічого не надіслано."
    ),
    "en": (
        "Sandro did not allow this: an action that goes out to the internet needs the system "
        "Sandro, which is not running here. Nothing was sent."
    ),
    "es": (
        "Sandro no lo ha permitido: una acción que sale a internet necesita el Sandro del "
        "sistema, que aquí no está. No se ha enviado nada."
    ),
    "pl": (
        "Sandro na to nie pozwolił: działanie wychodzące do internetu wymaga systemowego "
        "Sandro, a tutaj go nie ma. Nic nie zostało wysłane."
    ),
    "de": (
        "Sandro hat das nicht erlaubt: Eine Aktion, die ins Internet geht, braucht den "
        "System-Sandro, und der läuft hier nicht. Es wurde nichts gesendet."
    ),
    "fr": (
        "Sandro ne l'a pas autorisé : une action qui passe par internet a besoin du Sandro "
        "système, qui n'est pas présent ici. Rien n'a été envoyé."
    ),
    "it": (
        "Sandro non l'ha consentito: un'azione che va su internet richiede il Sandro di "
        "sistema, che qui non c'è. Non è stato inviato nulla."
    ),
    "ro": (
        "Sandro nu a permis acest lucru: o acțiune care iese pe internet are nevoie de Sandro"
        " de sistem, care aici nu rulează. Nu s-a trimis nimic."
    ),
    "cs": (
        "Sandro to nedovolil: akce, která jde na internet, potřebuje systémový Sandro, a ten "
        "tu neběží. Nic nebylo odesláno."
    ),
    "lt": (
        "Sandro to neleido: veiksmui, kuris eina į internetą, reikia sisteminio Sandro, o jo "
        "čia nėra. Niekas nebuvo išsiųsta."
    ),
    "ca": (
        "Sandro no ho ha permès: una acció que surt a internet necessita el Sandro del "
        "sistema, que aquí no hi és. No s'ha enviat res."
    ),
    "ca@valencia": (
        "Sandro no ho ha permés: una acció que ix a internet necessita el Sandro del sistema,"
        " que ací no està. No s'ha enviat res."
    ),
    "gl": (
        "Sandro non o permitiu: unha acción que sae a internet precisa o Sandro do sistema, "
        "que aquí non está. Non se enviou nada."
    ),
    "eu": (
        "Sandrok ez du onartu: internetera irteten den ekintza batek sistemako Sandro behar "
        "du, eta hemen ez dago. Ez da ezer bidali."
    ),
    "pt": (
        "O Sandro não o permitiu: uma ação que sai para a internet precisa do Sandro de "
        "sistema, que aqui não está. Nada foi enviado."
    ),
}


def applies(outcome: ToolOutcome) -> bool:
    """Whether Sandro refused one of these for its level, with nobody asked."""
    return (
        outcome.status == "denied"
        and outcome.code == "denied_level"
        and outcome.operation in OPERATIONS
    )


def say(lang: str | None) -> str:
    return SENTENCES.get(lang or "en", SENTENCES["en"])
