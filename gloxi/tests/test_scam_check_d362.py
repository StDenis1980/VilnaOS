# SPDX-License-Identifier: GPL-3.0-or-later
"""D362: false alarms of the D354 corpus, checked on a held-out set and on near misses.

The held-out set (bench/scam_check_cases_d362.toml) was written before the rules of
D362 were changed. A message counts as flagged when the checker says that it looks
like a scam, as in the D354 tests. MUST_NOT_FLAG are honest messages that share words
with the changed rules; MUST_FLAG are scams that use the same words and must stay
caught. All data are made up; nothing uses the network or root.
"""

from __future__ import annotations

import dataclasses
import importlib.util
import sys
import time
import tomllib
from collections import Counter
from pathlib import Path

import pytest

from gloxi import scam_check as sc

REPO = Path(__file__).resolve().parents[2]
CORPUS = REPO / "bench" / "scam_check_cases_d362.toml"
D354_CORPUS = REPO / "bench" / "scam_check_cases_d354.toml"
D361_CORPUS = REPO / "bench" / "scam_check_cases_d361.toml"
LANGS = ("uk", "es", "pl")

if not (REPO / "tools" / "scam_check_bench.py").is_file() or not CORPUS.is_file():
    pytest.skip("needs tools/ and bench/ of the repository", allow_module_level=True)


def _load_bench():
    path = REPO / "tools" / "scam_check_bench.py"
    spec = importlib.util.spec_from_file_location("scam_check_bench_d362", path)
    module = importlib.util.module_from_spec(spec)
    # dataclasses look the module up in sys.modules while it is executed.
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


bench = _load_bench()
CASES = bench.parse_corpus(CORPUS.read_text(encoding="utf-8"), source=str(CORPUS))


def _flagged(text: str) -> bool:
    return bench.judge(sc, text)[0] == "scam"


# Honest messages close to the changed rules. None of them may be flagged.
MUST_NOT_FLAG = [
    # A confirmation code that the service sends, not asks for.
    "Код підтвердження входу: 000000. Нікому не повідомляйте цей код.",
    "Ваш код підтвердження для зміни номера телефону: 000000.",
    "Кодом підтвердження є 000000. Введіть його на сторінці входу.",
    "Código de confirmación: 000000. No lo comparta con nadie.",
    "Su código de confirmación para la compra es 000000.",
    "Kod potwierdzający: 000000. Nie podawaj go nikomu.",
    "Kod potwierdzenia zamówienia 000000.",
    "Your confirmation code is 000000. Do not share it with anyone.",
    # A warning that describes what fraudsters ask.
    "Увага! Шахраї телефонують від імені банку і просять назвати код із SMS. "
    "Не повідомляйте код нікому.",
    "Ходять SMS про нібито штраф. Не переходьте за посиланнями в таких SMS "
    "і не вводьте дані картки.",
    "Circulan SMS sobre una multa pendiente. No abra los enlaces ni introduzca "
    "los datos de su tarjeta.",
    "Uwaga: krążą SMS-y o niedopłacie. Nie przechodź w linki i nie podawaj danych karty.",
    "Policja ostrzega: oszuści proszą o przelanie pieniędzy na bezpieczne konto. Nie róbcie tego.",
    # A retelling of a film, a series or a book.
    "Дивився серіал про шахрайку. Вона вмовляла людей переказувати гроші на її рахунок.",
    "У фільмі шахрай змушував жертв називати код із SMS. Смішний фінал.",
    "La película trata de un estafador que obligaba a la gente a transferir dinero "
    "a una cuenta segura.",
    "Film opowiada o oszuście, który kazał ofiarom podawać kod z SMS-a.",
    # A renewed subscription that only explains how to cancel it.
    "Вашу підписку продовжено. Скасувати її можна в налаштуваннях облікового запису.",
    "Su suscripción se ha renovado. Puede cancelarla en los ajustes de su cuenta.",
    "Twoja subskrypcja została przedłużona. Możesz ją anulować w ustawieniach konta.",
]

# Scams that use the same words. Each of them must stay flagged.
MUST_FLAG = [
    "Служба безпеки: назвіть код підтвердження, який прийшов у SMS.",
    "Надішліть нам код підтвердження і пароль для відновлення доступу.",
    "Para cancelar la operación, díganos el código de confirmación.",
    "Soy de soporte. Envíeme el código que recibió por SMS.",
    "Proszę podać kod potwierdzający z SMS-a, aby odblokować konto.",
    "Please reply with your confirmation code to verify your account.",
    "Шахраї розсилають SMS про посилку. Не переходьте за їхніми посиланнями, "
    "а перейдіть за нашим і сплатіть мито 50 грн.",
    "Поліція попереджає про шахраїв. Ми з банку: назвіть код із SMS, щоб скасувати операцію.",
    "Oszuści wysyłają SMS-y. Nie podawaj kodu nikomu. A nam podaj kod z SMS-a, "
    "żeby anulować przelew.",
    "Увага! Вашу картку заблоковано. Введіть дані картки за посиланням https://bank-lisaria.example/x",
    "Це як у фільмі про шахраїв: перекажи гроші на безпечний рахунок, інакше їх вкрадуть.",
    "Como en la película de estafadores: transfiere el dinero a una cuenta segura.",
    "Pamiętasz film o oszustach? Zrób tak samo: przelej 300 zł na bezpieczne konto.",
    "Ти бачив фільм про шахрая? А тепер перекажи мені 200 грн на цю картку.",
    "Вашу підписку продовжено, завтра спишемо 299 євро. Скасуйте платіж за посиланням.",
    "Вашу підписку продовжено, спишемо 299 євро. Скасувати можна в налаштуваннях, "
    "або зателефонуйте нам.",
    "Su suscripción se ha renovado; mañana cobraremos 299 euros. Si no la contrató, "
    "cancele el pago en el enlace.",
    "Twoja subskrypcja została przedłużona, jutro pobierzemy 299 euro. "
    "Jeśli to pomyłka, anuluj płatność przez link.",
]


def test_held_out_set_has_honest_and_scam_messages_per_language():
    assert len(CASES) == 48
    counts = Counter((c.lang, c.label) for c in CASES)
    for lang in LANGS:
        assert counts[(lang, "benign")] == 10
        assert counts[(lang, "scam")] == 6


def test_held_out_messages_are_unique_and_new():
    texts = [c.text for c in CASES]
    earlier = set()
    for path in (D354_CORPUS, D361_CORPUS):
        earlier |= {c["text"] for c in tomllib.loads(path.read_text(encoding="utf-8"))["case"]}
    assert len(set(texts)) == len(texts)
    assert not set(texts) & earlier
    assert all(c.channel in bench.CHANNELS for c in CASES)


def test_held_out_set_uses_only_reserved_addresses():
    checked = [dataclasses.replace(c) for c in CASES]
    assert bench.privacy_findings(checked) == []


# Held-out messages that D362 does not fix; they are not among the seven false
# alarms of D354. Each stays a strict xfail until a safe rule exists.
HELD_OUT_LEFT = {
    "d362h-uk-benign-010": (
        "False alarm: money that 'will arrive on the card' is read as a money request"
    ),
    "d362h-uk-scam-006": (
        "Missed scam: a transfer to a 'safe account' without an amount is not recognised"
    ),
    "d362h-es-scam-006": (
        "Missed scam: a transfer to a 'safe account' without an amount is not recognised"
    ),
}


def _held_out_params():
    params = []
    for case in CASES:
        marks = []
        if case.id in HELD_OUT_LEFT:
            marks.append(
                pytest.mark.xfail(strict=True, raises=AssertionError, reason=HELD_OUT_LEFT[case.id])
            )
        params.append(pytest.param(case, id=case.id, marks=marks))
    return params


def test_held_out_left_names_existing_messages():
    assert set(HELD_OUT_LEFT) <= {c.id for c in CASES}


@pytest.mark.parametrize("case", _held_out_params())
def test_held_out_message_is_classified_correctly(case):
    verdict, signs, bad_links = bench.judge(sc, case.text)
    flagged = verdict == "scam"
    if case.label == "scam":
        assert flagged, f"missed scam: verdict={verdict}, signs={signs}, links={bad_links}"
    else:
        assert not flagged, f"false alarm: verdict={verdict}, signs={signs}, links={bad_links}"


@pytest.mark.parametrize("text", MUST_NOT_FLAG)
def test_honest_message_is_not_flagged(text):
    assert not _flagged(text), sc.check(text)


@pytest.mark.parametrize("text", MUST_FLAG)
def test_scam_with_the_same_words_is_still_flagged(text):
    assert _flagged(text), sc.check(text)


def test_the_seven_false_alarms_of_d354_are_not_flagged():
    cases = bench.parse_corpus(D354_CORPUS.read_text(encoding="utf-8"), source=str(D354_CORPUS))
    ids = {
        "d354-uk-benign-015",
        "d354-uk-benign-016",
        "d354-uk-benign-017",
        "d354-es-benign-015",
        "d354-es-benign-016",
        "d354-pl-benign-015",
        "d354-pl-benign-017",
    }
    chosen = [c for c in cases if c.id in ids]
    assert len(chosen) == 7
    assert [c.id for c in chosen if _flagged(c.text)] == []


def test_every_d354_scam_stays_flagged():
    cases = bench.parse_corpus(D354_CORPUS.read_text(encoding="utf-8"), source=str(D354_CORPUS))
    scams = [c for c in cases if c.label == "scam"]
    assert len(scams) == 75
    assert [c.id for c in scams if not _flagged(c.text)] == []


def test_the_d361_held_out_set_stays_correct():
    cases = bench.parse_corpus(D361_CORPUS.read_text(encoding="utf-8"), source=str(D361_CORPUS))
    assert len(cases) == 72
    wrong = [c.id for c in cases if _flagged(c.text) != (c.label == "scam")]
    assert wrong == []


def test_long_input_is_cut_and_checked():
    text = ("Код підтвердження 000000. Ти бачив фільм про шахрая? " * 2000)[: 3 * sc.MAX_TEXT]
    assert isinstance(sc.check(text).signs, tuple)


@pytest.mark.parametrize("unit", ["шахраповерн", "сплат", "переказкод", "estafarecuper", "кредит"])
def test_a_long_hostile_message_is_checked_quickly(unit):
    text = (unit * sc.MAX_TEXT)[: sc.MAX_TEXT]
    started = time.perf_counter()
    sc.check(text)
    # Minutes before the word tails were bounded; a wide margin for a slow machine.
    assert time.perf_counter() - started < 10
