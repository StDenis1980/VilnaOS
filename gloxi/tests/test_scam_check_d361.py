# SPDX-License-Identifier: GPL-3.0-or-later
"""D361: missed scams of the D354 corpus, checked on a held-out set and on near misses.

The held-out set (bench/scam_check_cases_d361.toml) was written before the rules of
D361 were changed. A message counts as flagged when the checker says that it looks
like a scam, as in the D354 tests. The near misses are honest messages that share
words with the new rules and must not be flagged. All data are made up; nothing
uses the network or root.
"""

from __future__ import annotations

import dataclasses
import importlib.util
import sys
import tomllib
from collections import Counter
from pathlib import Path

import pytest

from gloxi import scam_check as sc

REPO = Path(__file__).resolve().parents[2]
CORPUS = REPO / "bench" / "scam_check_cases_d361.toml"
D354_CORPUS = REPO / "bench" / "scam_check_cases_d354.toml"
LANGS = ("uk", "es", "pl")

if not (REPO / "tools" / "scam_check_bench.py").is_file() or not CORPUS.is_file():
    pytest.skip("needs tools/ and bench/ of the repository", allow_module_level=True)


def _load_bench():
    path = REPO / "tools" / "scam_check_bench.py"
    spec = importlib.util.spec_from_file_location("scam_check_bench_d361", path)
    module = importlib.util.module_from_spec(spec)
    # dataclasses look the module up in sys.modules while it is executed.
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


bench = _load_bench()
CASES = bench.parse_corpus(CORPUS.read_text(encoding="utf-8"), source=str(CORPUS))

# Honest messages close to the new rules. None of them may be flagged.
NEAR_MISSES = [
    ("uk", "Квартира вільна. Завдаток — одна місячна плата, договір підпишемо після огляду."),
    (
        "uk",
        "Вашу підписку продовжено. Дякуємо, що залишаєтеся з нами! Керувати нею можна в кабінеті.",
    ),
    (
        "uk",
        "Строк дії вашої поштової скриньки не обмежений, нічого підтверджувати не треба.",
    ),
    ("uk", "Інструкція: як встановити програму з файлу setup.exe, описано на нашому сайті."),
    (
        "uk",
        "Банк ніколи не просить фразу відновлення. Не вводьте її ніде, крім застосунку гаманця.",
    ),
    ("uk", "Кредит на авто оформлено. Графік платежів надішлемо на пошту."),
    ("uk", "Шановні партнери, наші банківські реквізити не змінилися, платіть як завжди."),
    ("uk", "Інвестування пов'язане з ризиком, минулі результати не гарантують прибутку."),
    (
        "es",
        "El piso está libre. La fianza es de un mes; firmaremos el contrato después de la visita.",
    ),
    (
        "es",
        "Su suscripción se ha renovado. ¡Gracias por seguir con nosotros! "
        "Puede gestionarla en su área.",
    ),
    (
        "es",
        "Instrucciones: cómo instalar el programa desde el archivo setup.exe se explica en la web.",
    ),
    (
        "es",
        "El banco nunca pide la frase de recuperación. No la escriba en ningún sitio salvo la app.",
    ),
    ("es", "Sus datos bancarios no han cambiado; pague como siempre en la cuenta de siempre."),
    ("es", "Invertir conlleva riesgo; los resultados pasados no garantizan beneficios."),
    ("pl", "Mieszkanie jest wolne. Kaucja to jeden czynsz; umowę podpiszemy po obejrzeniu."),
    (
        "pl",
        "Twoja subskrypcja została przedłużona. Dziękujemy, że jesteś z nami! "
        "Możesz nią zarządzać.",
    ),
    ("pl", "Instrukcja: jak zainstalować program z pliku setup.exe, opisano na naszej stronie."),
    (
        "pl",
        "Bank nigdy nie prosi o frazę odzyskiwania. "
        "Nie wpisuj jej nigdzie poza aplikacją portfela.",
    ),
    ("pl", "Nasze dane bankowe się nie zmieniły, prosimy płacić jak zawsze na to samo konto."),
    ("pl", "Dziękujemy za zakup karty podarunkowej. Wyślemy ją pocztą w ciągu trzech dni."),
    ("en", "Download the installer setup.exe from our official page and check its signature."),
    ("en", "Never type your recovery phrase on a website. We will never ask for it."),
]


def _flagged(text: str) -> bool:
    verdict, _, _ = bench.judge(sc, text)
    return verdict == "scam"


def test_held_out_set_has_12_scam_and_12_honest_messages_per_language():
    assert len(CASES) == 72
    assert Counter((c.lang, c.label) for c in CASES) == {
        (lang, label): 12 for lang in LANGS for label in ("scam", "benign")
    }


def test_held_out_messages_are_new_and_unique():
    texts = [c.text for c in CASES]
    old = tomllib.loads(D354_CORPUS.read_text(encoding="utf-8"))["case"]
    assert len(set(texts)) == len(texts)
    assert not set(texts) & {c["text"] for c in old}


def test_held_out_set_uses_only_reserved_addresses():
    checked = []
    for case in CASES:
        # clip.scr is a file name in a URL path, not a host. The benchmark's
        # privacy check does not know the .scr ending; the host is still checked.
        text = case.text.replace(
            "https://video-share-lisaria.example/clip.scr",
            "https://video-share-lisaria.example/",
        )
        checked.append(dataclasses.replace(case, text=text))
    assert bench.privacy_findings(checked) == []


@pytest.mark.parametrize("case", [pytest.param(c, id=c.id) for c in CASES])
def test_held_out_message_is_classified_correctly(case):
    verdict, signs, bad_links = bench.judge(sc, case.text)
    flagged = verdict == "scam"
    if case.label == "scam":
        assert flagged, f"missed scam: verdict={verdict}, signs={signs}, links={bad_links}"
    else:
        assert not flagged, f"false alarm: verdict={verdict}, signs={signs}, links={bad_links}"


@pytest.mark.parametrize(("lang", "text"), NEAR_MISSES, ids=[f"{i:02d}" for i in range(22)])
def test_near_miss_is_not_flagged(lang, text):
    assert not _flagged(text), (lang, sc.check(text))


@pytest.mark.parametrize(
    "text",
    [
        "https://files-lisaria.example/photo.scr",
        "See https://files-lisaria.example/invoice.pdf.exe now",
        "Pobierz: https://files-lisaria.example/app.apk",
    ],
)
def test_link_to_a_program_file_is_flagged(text):
    assert "program" in sc.check(text).signs


@pytest.mark.parametrize(
    "text",
    [
        "Rachunek: https://energy.example.com/bills",
        "Report: https://docs.example.org/report.exe.pdf",
        "The file album.exe is attached.",
    ],
)
def test_ordinary_links_and_file_names_are_not_programs(text):
    assert "program" not in sc.check(text).signs


def test_every_sign_has_a_sentence_in_every_language():
    names = {name for name, _ in (*sc._SIGNS, *sc._SIGNS_D361)}
    for lang, say in sc.SAY.items():
        assert names <= set(say), lang


def test_long_input_is_cut_and_checked():
    text = ("підписку продовжено скасуйте " * 2000)[: 3 * sc.MAX_TEXT]
    assert isinstance(sc.check(text).signs, tuple)


def test_words_far_apart_are_not_one_sign():
    near = "Мошенники? Ваш кредит одобрен: внесіть страховий внесок."
    assert "money" in sc.check(near).signs
    far = "Кредит " + "а " * 200 + "сплати внесок"
    assert "money" not in sc.check(far).signs
