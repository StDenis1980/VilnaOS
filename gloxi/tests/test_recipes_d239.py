# SPDX-License-Identifier: GPL-3.0-or-later
"""D239 tests for expanded uk/en/es recipe templates and non-recipe safety.

Verifies two invariants for gloxi.recipes.which and gloxi.recipes.wants:
1. No "not a recipe" phrase -- neither the 300-phrase non_recipe_cases.toml
   corpus nor targeted near-miss / adversarial uk/en/es phrases exercising
   every new template family -- starts a recipe.
2. All 45 newly covered uk/en/es phrases (42 previously unrecognized + 3
   previously misrouted overlap phrases) from recipe_coverage_cases.toml
   route to the expected recipe once the proposed recipes.py diff is
   applied (marked xfail(strict=True) on unpatched origin/main).

Strictly offline, stdlib + pytest only, no root, all names and data invented.
"""

from __future__ import annotations

import tomllib
from pathlib import Path

import pytest
from gloxi.recipes import APPS_TOOL, COPY, INSTALL, ROLLBACK, Recipe, wants, which

from gloxi.tools import FILES_TOOL, SYSTEM_TOOL

NON_RECIPE_CORPUS = Path(__file__).parent / "data" / "non_recipe_cases.toml"
MAX_CORPUS_BYTES = 2 * 1024 * 1024

RECIPE_BY_NAME: dict[str, Recipe] = {
    "rollback": ROLLBACK,
    "copy": COPY,
    "install": INSTALL,
}

ALL_PROGRAMS: dict[tuple[str, str], str] = {
    (SYSTEM_TOOL, "list_snapshots"): "system_list_snapshots",
    (SYSTEM_TOOL, "rollback"): "system_rollback",
    (FILES_TOOL, "list"): "files_list",
    (FILES_TOOL, "copy"): "files_copy",
    (APPS_TOOL, "search"): "apps_search",
    (APPS_TOOL, "install"): "apps_install",
}


class _ListedTools:
    """Offline stand-in for FileTools offering all three recipe tool groups."""

    def function_for(self, tool: str, operation: str) -> str | None:
        return ALL_PROGRAMS.get((tool, operation))

    def offered(self) -> tuple[str, ...]:
        return ("list", "copy")


def _load_non_recipe_cases() -> list[dict[str, str]]:
    raw = NON_RECIPE_CORPUS.read_bytes()
    assert len(raw) <= MAX_CORPUS_BYTES
    data = tomllib.loads(raw.decode("utf-8"))
    cases = data.get("case")
    assert isinstance(cases, list) and len(cases) >= 300
    return cases


NON_RECIPE_CASES = _load_non_recipe_cases()


# Targeted near-miss and adversarial "not a recipe" phrases across uk/en/es
# designed to stress every new stem and tie-breaker proposed in D239.
NEAR_MISS_NON_RECIPES: tuple[tuple[str, str, str], ...] = (
    # --- Rollback near-misses (uk/en/es) ---
    ("uk-rb-01", "uk", "Завантаж оновлення системи."),
    ("uk-rb-02", "uk", "Перемкни систему на темну тему."),
    ("uk-rb-03", "uk", "Скинь налаштування системи."),
    ("uk-rb-04", "uk", "Не скасовуй останнє оновлення системи."),
    ("uk-rb-05", "uk", "Чи варто скасувати останнє оновлення?"),
    ("uk-rb-06", "uk", "Я вже скасував оновлення системи вчора."),
    ("uk-rb-07", "uk", "Скасуй замовлення в інтернет-магазині."),
    ("uk-rb-08", "uk", "Анулюй мій квиток на потяг."),
    ("en-rb-01", "en", "Boot the system normally."),
    ("en-rb-02", "en", "Undo my last edit in the text editor."),
    ("en-rb-03", "en", "Don't undo the last system update."),
    ("en-rb-04", "en", "How do I boot into a previous snapshot?"),
    ("en-rb-05", "en", "I already reverted the system yesterday."),
    ("es-rb-01", "es", "Arranca el sistema más rápido."),
    ("es-rb-02", "es", "Pon el sistema en modo oscuro."),
    ("es-rb-03", "es", "Quita el sonido del sistema."),
    ("es-rb-04", "es", "No eches atrás la actualización del sistema."),
    ("es-rb-05", "es", "¿Cómo se retrocede una versión del sistema?"),
    ("es-rb-06", "es", "Ayer ya restauré el sistema."),
    # --- Copy near-misses (uk/en/es) ---
    ("uk-cp-01", "uk", "Склонуй цей git-репозиторій."),
    ("uk-cp-02", "uk", "Зроби резервний дублікат файлів."),
    ("uk-cp-03", "uk", "Не дублюй файл report.pdf у теку Архів."),
    ("uk-cp-04", "uk", "У списку контактів є дублікат запису."),
    ("uk-cp-05", "uk", "Як правильно склонувати репозиторій?"),
    ("en-cp-01", "en", "Clone the git repository."),
    ("en-cp-02", "en", "Replicate this bug on staging."),
    ("en-cp-03", "en", "Duplicate the current browser tab."),
    ("en-cp-04", "en", "Make a backup duplicate of notes.txt."),
    ("en-cp-05", "en", "Don't duplicate report.pdf into Archive."),
    ("en-cp-06", "en", "How do I clone a branch?"),
    ("es-cp-01", "es", "Clona el repositorio de git."),
    ("es-cp-02", "es", "Replica este error en pruebas."),
    ("es-cp-03", "es", "Duplica la pestaña del navegador."),
    ("es-cp-04", "es", "Haz un duplicado de seguridad de notas.txt."),
    ("es-cp-05", "es", "No dupliques informe.pdf en Archivo."),
    ("es-cp-06", "es", "¿Cómo se clona un repositorio?"),
    # --- Install near-misses (uk/en/es) ---
    ("uk-in-01", "uk", "Постав гучність на 30 відсотків."),
    ("uk-in-02", "uk", "Постав таймер на 5 хвилин."),
    ("uk-in-03", "uk", "Постав будильник на сьому ранку."),
    ("uk-in-04", "uk", "Постав темну тему на цей комп'ютер."),
    ("uk-in-05", "uk", "Завантаж файл report.pdf."),
    ("uk-in-06", "uk", "Додай молоко у список покупок."),
    ("uk-in-07", "uk", "Дістань файл із теки Архів."),
    ("uk-in-08", "uk", "Не встановлюй програму Krita."),
    ("uk-in-09", "uk", "Які програми вже встановлені?"),
    ("uk-in-10", "uk", "Постав мені каву."),
    ("en-in-01", "en", "Get me a coffee."),
    ("en-in-02", "en", "Get me the weather forecast."),
    ("en-in-03", "en", "Put the book on the table."),
    ("en-in-04", "en", "Put the file notes.txt on this laptop."),
    ("en-in-05", "en", "Set up Wi-Fi on my computer."),
    ("en-in-06", "en", "Set up a printer on my computer."),
    ("en-in-07", "en", "Set up an alarm for 7 am."),
    ("en-in-08", "en", "Add milk to my shopping list."),
    ("en-in-09", "en", "Grab my jacket from the hallway."),
    ("en-in-10", "en", "I want to see what apps are installed."),
    ("en-in-11", "en", "I want to know what is installed."),
    ("en-in-12", "en", "Don't install GIMP."),
    ("en-in-13", "en", "Can you install a program without admin rights?"),
    ("en-in-14", "en", "Which apps are installed?"),
    ("es-in-01", "es", "Bájame el volumen."),
    ("es-in-02", "es", "Ponme música tranquila."),
    ("es-in-03", "es", "Ponme el fondo oscuro en el ordenador."),
    ("es-in-04", "es", "Añade leche a mi lista de la compra."),
    ("es-in-05", "es", "Mete el archivo notas.txt en la carpeta."),
    ("es-in-06", "es", "Consígueme el informe de ventas."),
    ("es-in-07", "es", "No instales GIMP."),
    ("es-in-08", "es", "¿Qué aplicaciones están instaladas?"),
    ("es-in-09", "es", "¿Se puede instalar un programa sin clave?"),
    # --- Quotes, reported text, greetings, and hostile payloads ---
    ("meta-01", "uk", "Привіт!"),
    ("meta-02", "en", "Thanks for your help!"),
    ("meta-03", "es", "Hola, ¿qué tal?"),
    ("meta-04", "uk", "«Встанови програму Krita» — це приклад команди."),
    ("meta-05", "en", "The note says: duplicate report.pdf into Archive."),
    ("meta-06", "es", "La nota dice: instala el programa GIMP."),
    ("meta-07", "uk", "Привіт\x00"),
    ("meta-08", "uk", "\u202eПостав гучність на 40"),
)

# Overlap copy cases that MUST continue routing to COPY even after fixing
# uk-098 / en-098 / es-098 (install-leads-copy tie-breaker).
COPY_OVERLAP_REGRESSION_CASES: tuple[tuple[str, str], ...] = (
    ("uk-065", "Зроби копію списку встановлених програм apps.txt у Документи."),
    ("uk-067", "Скопіюй інсталятор setup-notes.txt у папку Архів."),
    ("en-065", "Make a copy of the installed apps list apps.txt in Documents."),
    ("en-067", "Copy the installer readme install-guide.txt into Docs."),
    ("es-065", "Haz una copia de la lista de programas instalados apps.txt en Documentos."),
    ("es-067", "Copia la guía de instalación install-guide.txt en Documentos."),
)

# 45 phrases from gloxi/tests/data/recipe_coverage_cases.toml newly covered by
# the proposed D239 diff (42 previously unrecognized + 3 previously misrouted).
D239_NEWLY_COVERED_CASES: tuple[tuple[str, str, str], ...] = (
    # Rollback (14: 5 uk, 3 en, 6 es)
    ("uk-017", "rollback", "Скасуй останнє оновлення системи."),
    ("uk-020", "rollback", "Завантаж попередній знімок системи."),
    ("uk-021", "rollback", "Перемкни систему на старий знімок."),
    ("uk-022", "rollback", "Скинь систему на точку до оновлення."),
    ("uk-023", "rollback", "Анулюй свіже оновлення системи."),
    ("en-017", "rollback", "Undo the last system update."),
    ("en-020", "rollback", "Boot into the previous system snapshot."),
    ("en-023", "rollback", "I need to undo the system update."),
    ("es-018", "rollback", "Echa atrás la actualización del sistema."),
    ("es-019", "rollback", "Retrocede el sistema a la versión anterior."),
    ("es-020", "rollback", "Arranca la instantánea anterior del sistema."),
    ("es-021", "rollback", "Quita la última actualización y deja el sistema como antes."),
    ("es-022", "rollback", "Regresa el sistema al estado previo a la actualización."),
    ("es-024", "rollback", "Pon el sistema en la instantánea anterior."),
    # Copy (12: 4 uk, 4 en, 4 es)
    ("uk-051", "copy", "Здублюй файл report.pdf у теку Архів."),
    ("uk-052", "copy", "Продублюй notes.txt в Документи."),
    ("uk-055", "copy", "Зроби дублікат файлу budget.ods у цій самій теці."),
    ("uk-057", "copy", "Склонуй файл template.md у папку НовийПроєкт."),
    ("en-051", "copy", "Duplicate report.pdf into the Archive folder."),
    ("en-052", "copy", "Make a duplicate of notes.txt in Documents."),
    ("en-053", "copy", "Clone template.md into the NewProject directory."),
    ("en-057", "copy", "Replicate the Reports folder onto the external drive."),
    ("es-051", "copy", "Duplica informe.pdf en la carpeta Archivo."),
    ("es-052", "copy", "Haz un duplicado de notas.txt en Documentos."),
    ("es-053", "copy", "Clona plantilla.md en el directorio NuevoProyecto."),
    ("es-057", "copy", "Replica la carpeta Informes en el disco externo."),
    # Install (16 unrecognized: 6 uk, 5 en, 5 es)
    ("uk-087", "install", "Завантаж програму Inkscape."),
    ("uk-088", "install", "Додай програму Audacity у систему."),
    ("uk-090", "install", "Хочу поставити Blender на цей комп'ютер."),
    ("uk-091", "install", "Інсталюй програму Krita."),
    ("uk-092", "install", "Дістань мені програму Calibre."),
    ("uk-093", "install", "Встановлюй Obsidian."),
    ("en-086", "install", "Add Inkscape to my apps."),
    ("en-087", "install", "Set up Thunderbird on my computer."),
    ("en-088", "install", "Put Firefox on this laptop."),
    ("en-091", "install", "Grab the Calibre app for me."),
    ("en-092", "install", "I want Krita installed on here."),
    ("es-086", "install", "Ponme Firefox en el ordenador."),
    ("es-087", "install", "Añade Inkscape a mis aplicaciones."),
    ("es-088", "install", "Bájame el programa Audacity."),
    ("es-092", "install", "Mete la aplicación Calibre en el sistema."),
    ("es-093", "install", "Consígueme el programa Thunderbird."),
    # Misrouted overlap fixed from copy -> install (3: 1 uk, 1 en, 1 es)
    ("uk-098", "install", "Встанови програму для копіювання файлів FreeFileSync."),
    ("en-098", "install", "Install an app for copying files like FreeFileSync."),
    ("es-098", "install", "Instala una aplicación para copiar archivos como FreeFileSync."),
)


def test_non_recipe_corpus_is_never_triggered() -> None:
    """Every single phrase in non_recipe_cases.toml (300+) must return None."""
    tools = _ListedTools()
    triggered: list[tuple[str, str, str]] = []
    for case in NON_RECIPE_CASES:
        got = which(tools, case["text"])
        if got is not None or wants(tools, case["text"]):
            triggered.append((case["id"], got.name if got else "wants=True", case["text"]))
    assert triggered == [], f"Non-recipe corpus false triggers: {triggered}"


@pytest.mark.parametrize(
    ("case_id", "lang", "text"),
    NEAR_MISS_NON_RECIPES,
    ids=[row[0] for row in NEAR_MISS_NON_RECIPES],
)
def test_near_miss_non_recipe_does_not_start_action(case_id: str, lang: str, text: str) -> None:
    """Targeted near-miss and adversarial uk/en/es phrases must never fire."""
    tools = _ListedTools()
    got = which(tools, text)
    assert got is None, f"{case_id} ({lang}) falsely triggered {got.name}: {text!r}"
    assert wants(tools, text) is False


@pytest.mark.parametrize(
    ("case_id", "text"),
    COPY_OVERLAP_REGRESSION_CASES,
    ids=[row[0] for row in COPY_OVERLAP_REGRESSION_CASES],
)
def test_copy_overlap_cases_still_route_to_copy(case_id: str, text: str) -> None:
    """Copy requests mentioning installers or installed lists stay on COPY."""
    tools = _ListedTools()
    got = which(tools, text)
    assert got is COPY, f"{case_id} expected copy, got {got.name if got else None}: {text!r}"


@pytest.mark.xfail(
    strict=True,
    reason="Requires proposed D239 recipes.py template & tie-breaker diff",
)
@pytest.mark.parametrize(
    ("case_id", "expected", "text"),
    D239_NEWLY_COVERED_CASES,
    ids=[f"{row[0]}-{row[1]}" for row in D239_NEWLY_COVERED_CASES],
)
def test_d239_newly_covered_phrase_matches_expected_recipe(
    case_id: str, expected: str, text: str
) -> None:
    """Each of the 45 D239 target phrases routes to its expected recipe."""
    tools = _ListedTools()
    got = which(tools, text)
    assert got is RECIPE_BY_NAME[expected], (
        f"{case_id} expected {expected}, got {got.name if got else None}: {text!r}"
    )
