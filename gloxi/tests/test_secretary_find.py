# SPDX-License-Identifier: GPL-3.0-or-later
"""«Знайди програму для…» (#619): which messages ask for an app, and what Gloxi says."""

from __future__ import annotations

import json
from datetime import date

import pytest
from test_secretary import PROGRAMS, Tools, run

from gloxi import recipes, secretary_find
from gloxi.secretary import APPS_TOOL, State, detect

FIND_PROGRAMS = {
    **PROGRAMS,
    (APPS_TOOL, "search"): "apps_search",
    (APPS_TOOL, "install"): "apps_install",
}
FOUND = {
    "apps": [
        {"app_id": "org.x.Cut", "name": "Cut", "summary": "Video editor", "pick": "music"},
        {"app_id": "org.x.Trim", "name": "Trim", "summary": "Trim clips", "installed": True},
    ]
}

# One request in each of the 15 languages, and a word the query must keep.
ASKED = [
    ("Знайди програму для монтажу відео", "відео"),
    ("Find me an app to edit videos", "videos"),
    ("Busca un programa para editar vídeos", "vídeos"),
    ("Znajdź program do montażu wideo", "wideo"),
    ("Finde ein Programm zum Videoschneiden", "Videoschneiden"),
    ("Trouve une application pour monter des vidéos", "vidéos"),
    ("Trova un programma per montare video", "video"),
    ("Găsește o aplicație pentru editare video", "video"),
    ("Najdi program na úpravu videa", "videa"),
    ("Rask programą vaizdo įrašams redaguoti", "vaizdo"),
    ("Busca una aplicació per editar vídeos", "vídeos"),
    ("Busca una aplicació per a editar vídeos, per favor", "vídeos"),
    ("Busca un programa para editar vídeos, por favor", "vídeos"),
    ("Bilatu bideoak editatzeko programa bat", "bideoak"),
    ("Procura um programa para editar vídeos", "vídeos"),
]


def tools(**results):
    return Tools(results, programs=FIND_PROGRAMS)


@pytest.mark.parametrize(("text", "kept"), ASKED)
def test_a_request_for_an_app_is_searched_in_the_store(text, kept):
    t = tools(search=FOUND)
    assert recipes.which(t, text) is None
    answer = run(t, text)[0]
    ((name, args),) = t.calls
    assert name == "apps_search"
    assert kept in args["query"]
    assert "Cut — Video editor" in answer and "Trim — Trim clips" in answer


@pytest.mark.parametrize(
    "text",
    [
        "Яку програму порадиш для малювання?",
        "Мені потрібна програма для нотаток",
        "Програма для монтажу відео",
        "Which app can I use to record my screen?",
        "Recommend a photo editor",
        "Знайди гру в шахи",
        "Ich suche eine gute App für Notizen",
        "Find an app for the weather",
        "Знайди програму для пошти",
        "Find an app to manage my files",
        "Find a file manager app",
        "Які програми є для нотаток?",
        "Jaki program do rysowania?",
        "What games are there for kids?",
    ],
)
def test_other_ways_to_ask_for_an_app(text):
    assert detect(tools(), text, State()) == "apps_find"


@pytest.mark.parametrize(
    "text",
    [
        "Знайди лист про програму лояльності",
        "Знайди в пошті програму конференції",
        "Знайди програму конференції",
        "Find the workout program in my documents",
        "Напиши програму для сортування чисел",
        "Write a program to rename files",
        "Які програми встановлені?",
        "What apps do I have installed?",
        "Відкрий програму для малювання",
        "Не шукай програму для відео",
        "Встанови програму для монтажу відео",
        "What is a good recipe for dinner?",
        "Як працює ця програма?",
        # Questions about the computer, one's own things and television (review of #914).
        "Яка програма зараз грає музику?",
        "Які програми гальмують комп'ютер?",
        "Чи є оновлення для програм?",
        "Яка гра сьогодні по телевізору?",
        "Знайди гру, яку я зберіг учора",
        "Which app is using the most memory?",
        "Which apps do I have?",
        "What program is running",
        "What games are on tonight?",
        "Find the app settings",
        "Знайди файл програми",
        "Which app is connected to the internet?",
    ],
)
def test_other_requests_are_not_a_search_of_the_store(text):
    assert detect(tools(), text, State()) != "apps_find"


def test_without_the_programs_tool_the_model_answers_as_before():
    assert detect(Tools(), "Знайди програму для малювання", State()) is None


def test_the_answer_marks_picks_and_offers_one_that_is_not_installed():
    t = tools(search={"apps": [FOUND["apps"][1], FOUND["apps"][0]]})
    answer = run(t, "Find an app to edit videos")[0]
    assert "recommended by Vilna" in answer and "already installed" in answer
    assert "Install Cut" in answer


def test_a_request_without_a_purpose_asks_for_it_and_searches_nothing():
    t = tools(search=FOUND)
    answer = run(t, "Порадь якусь програму")[0]
    assert not t.calls
    assert answer == secretary_find.SAY["uk"]["find_need"]


def test_nothing_found_is_said_and_no_app_is_made_up():
    t = tools(search={"apps": []})
    answer = run(t, "Find an app to tune a theremin")[0]
    assert "theremin" in answer
    assert "Install" not in answer


@pytest.mark.parametrize("lang", sorted(secretary_find.SAY))
def test_the_offered_sentence_starts_the_install_recipe(lang):
    said = secretary_find.SAY[lang]["find_how"].format(name="Kdenlive")
    sentence = said[said.index(":") + 1 :].strip(' .“”„«»"')
    assert recipes.which(tools(), sentence) is recipes.INSTALL


def test_a_name_that_is_part_of_another_is_offered_by_its_id():
    t = tools(
        search={
            "apps": [
                {"app_id": "org.x.Cut", "name": "Cut"},
                {"app_id": "org.x.CutPlus", "name": "Cut Plus"},
            ]
        }
    )
    assert "Install org.x.Cut”" in run(t, "Find an app to edit videos")[0]


# Phrases that were missed on a real computer (KLX, 28.12).
@pytest.mark.parametrize(
    "text",
    [
        "Яка програма вміє читати електронні книжки?",
        "Чим тут редагувати фото?",
        "Є програма для читання книжок?",
        "Є якась програма для відеодзвінків?",
        "Порадь торент-клієнт",
        "Потрібен застосунок для резервних копій",
    ],
)
def test_more_ways_to_ask_that_were_missed_on_a_real_computer(text):
    assert detect(tools(), text, State()) == "apps_find"


@pytest.mark.parametrize(
    "text",
    [
        "У мене є програма для фото, вона зависає",
        "Чим зайнятий диск?",
        "Чим небезпечно сканувати QR-коди?",
        "Чим шкідливо довго монтувати відео?",
        "Чим відрізняється сканувати від фотографувати?",
        "Чим корисно малювати дітям?",
        "Є app для банку, чи безпечно ним користуватися?",
    ],
)
def test_having_a_program_or_asking_about_the_disk_is_no_search(text):
    assert detect(tools(), text, State()) != "apps_find"


def test_a_spanish_request_is_not_answered_in_portuguese():
    answer = run(tools(search=FOUND), "Busca una aplicación para escanear documentos")[0]
    assert secretary_find.SAY["es"]["find_head"] in answer


class Install:
    """The programs tool for the install recipe: two apps answer every search."""

    def __init__(self, apps):
        self.tools = tools(search={"apps": apps}, install={})

    def run(self, text, offered):
        engine = recipes.RecipeEngine(
            self.tools,
            lambda *a, **k: json.dumps({"app_id": offered[-1]["app_id"]}),
            today=date(2026, 12, 28),
            user_turn=1,
            offered=offered,
        )
        "".join(engine.run(text))
        return [args for name, args in self.tools.calls if name == "apps_install"]


PAINT = {"app_id": "org.x.Paint", "name": "Paint"}
TUX = {"app_id": "org.x.TuxPaint", "name": "Tux Paint"}
ZERO = {"app_id": "org.x.Zero", "name": "0 A.D."}


@pytest.mark.parametrize(
    ("text", "shown", "installed"),
    [
        ("Встанови Paint", [PAINT], "org.x.Paint"),
        ("Встанови Tux Paint, будь ласка", [PAINT, TUX], "org.x.TuxPaint"),
        ("Install 0 A.D.", [ZERO], "org.x.Zero"),
        ("Install org.x.TuxPaint", [TUX], "org.x.TuxPaint"),
    ],
)
def test_installing_a_shown_app_picks_that_one_among_several(text, shown, installed):
    (call,) = Install([PAINT, TUX, ZERO]).run(text, shown)
    assert call["app_id"] == installed


def test_a_longer_name_is_not_taken_for_the_shorter_one_that_was_shown():
    assert not Install([PAINT, TUX]).run("Install Tux Paint", [PAINT])


def test_the_find_answer_is_remembered_for_the_install():
    state = State()
    run(tools(search=FOUND), "Find an app to edit videos", state=state)
    assert state.recent("found_apps") == [{"name": "Cut", "app_id": "org.x.Cut"}]


def test_a_web_address_in_an_install_request_is_not_searched_as_an_app_id():
    install = Install([PAINT, TUX])
    install.run("Встанови Telegram з www.telegram.org", [PAINT])
    assert install.tools.calls[0][1]["query"] != "www.telegram.org"
    assert "Telegram" in install.tools.calls[0][1]["query"]


@pytest.mark.parametrize(
    "text",
    [
        "Чим обрізати відео?",
        "Чим можна склеїти відео",
        "Чим відкрити djvu?",
        "Якою програмою відкрити pdf?",
        "What can I use to trim a video?",
        "¿Con qué recortar un vídeo?",
        "Czym przyciąć wideo?",
        "Womit kann ich ein Video schneiden?",
        "Avec quoi couper une vidéo ?",
        "Kuo apkirpti vaizdo įrašą?",
    ],
)
def test_asking_with_what_to_do_something_is_a_search(text):
    assert detect(tools(), text, State()) == "apps_find"


@pytest.mark.parametrize(
    "text",
    [
        "Чим відкрити пляшку?",
        "Чим обрізати яблуню?",
        "Чим відкрити цей файл?",
        "Чим небезпечно відкривати pdf з пошти?",
        "What can I use to open a bottle?",
        "Чим відкрити pdf, що я вчора завантажив?",
    ],
)
def test_asking_with_what_about_other_things_is_no_search(text):
    assert detect(tools(), text, State()) != "apps_find"


def test_close_apps_are_said_to_be_no_answer_and_not_offered_to_install():
    close = {"apps": [], "close": [{"app_id": "org.x.Cut", "name": "Cut"}]}
    answer = run(tools(search=close), "Find an app to tune a theremin")[0]
    assert secretary_find.SAY["en"]["find_close"] in answer and "• Cut" in answer
    assert secretary_find.SAY["en"]["find_head"] not in answer
    assert "Install " not in answer
