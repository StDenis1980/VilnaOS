# SPDX-License-Identifier: GPL-3.0-or-later
"""«Знайди програму для…» (#619): which messages ask for an app, and what Gloxi says."""

from __future__ import annotations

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
