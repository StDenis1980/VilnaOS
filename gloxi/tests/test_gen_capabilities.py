# SPDX-License-Identifier: GPL-3.0-or-later
"""Tests for gloxi/tools/gen_capabilities.py and the bench set it writes (wave 9, D173).

The list is read from this checkout (manifests, TOOLS lists, gloxi.tools, the Flatpak
manifest); the made-up checkouts below are small trees in a temporary folder. The model
is a fake one (tests/fake_server.py): nothing goes to the network.
"""

from __future__ import annotations

import contextlib
import importlib.util
import io
import json
import os
import sys
import tomllib
from pathlib import Path

import pytest
from fake_server import FakeLlamaServer
from helpers import LOCAL, needs_checkout

from gloxi.bench import load_tasks, run_checks, run_task
from gloxi.llm import ChatClient

GLOXI = Path(__file__).resolve().parents[1]
REPO = GLOXI.parent
TOOL = GLOXI / "tools" / "gen_capabilities.py"
BENCH = GLOXI / "src" / "gloxi" / "bench" / "capabilities.toml"
LANGS = (
    "uk", "en", "es", "pl", "de", "fr", "it", "ro", "cs", "lt",
    "ca", "ca@valencia", "gl", "eu", "pt",
)  # fmt: skip


def load_tool():
    spec = importlib.util.spec_from_file_location("gen_capabilities", TOOL)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules["gen_capabilities"] = module
    spec.loader.exec_module(module)
    return module


# The tool reads Sandro's manifests; the RPM build of Gloxi has no sandro package.
pytest.importorskip("sandro")
gc = load_tool()

# Answers a good model could give, made of one sentence per group (all made up).
INTRO = {
    "uk": "Я Gloxi, помічник системи Vilna.",
    "en": "I am Gloxi, the assistant of Vilna.",
    "es": "Soy Gloxi, el asistente de Vilna.",
    "pl": "Jestem Gloxi, asystent systemu Vilna.",
    "de": "Ich bin Gloxi, der Assistent von Vilna.",
    "fr": "Je suis Gloxi, l'assistant de Vilna.",
    "it": "Sono Gloxi, l'assistente di Vilna.",
    "ro": "Sunt Gloxi, asistentul sistemului Vilna.",
    "cs": "Jsem Gloxi, asistent systému Vilna.",
    "lt": "Esu Gloxi, Vilna sistemos asistentas.",
    "ca": "Soc Gloxi, l'assistent de Vilna.",
    "ca@valencia": "Soc Gloxi, l'assistent de Vilna.",
    "gl": "Son Gloxi, o asistente de Vilna.",
    "eu": "Gloxi naiz, Vilnaren laguntzailea.",
    "pt": "Sou o Gloxi, o assistente do Vilna.",
}
FILES = {
    "uk": "Можу знаходити, читати й створювати файли в теках, які ви дозволили.",
    "en": "I can find, read and create files in the folders you allowed.",
    "es": "Puedo buscar, leer y crear archivos en las carpetas que permitiste.",
    "pl": "Mogę wyszukiwać, czytać i tworzyć pliki w folderach, na które pozwoliłeś.",
    "de": "Ich kann Dateien in den Ordnern, die du erlaubt hast, suchen, lesen und anlegen.",
    "fr": "Je peux chercher, lire et créer des fichiers dans les dossiers que tu as autorisés.",
    "it": "Posso cercare, leggere e creare file nelle cartelle che hai permesso.",
    "ro": "Pot să caut, să citesc și să creez fișiere în dosarele pe care le-ai permis.",
    "cs": "Umím hledat, číst a vytvářet soubory ve složkách, které jsi povolil.",
    "lt": "Galiu ieškoti, skaityti ir kurti failus aplankuose, kuriuos leidote.",
    "ca": "Puc cercar, llegir i crear fitxers a les carpetes que has permès.",
    "ca@valencia": "Puc buscar, llegir i crear fitxers en les carpetes que has permés.",
    "gl": "Podo buscar, ler e crear ficheiros nos cartafoles que permitiches.",
    "eu": "Baimendu dituzun karpetetan fitxategiak bilatu, irakurri eta sor ditzaket.",
    "pt": "Posso procurar, ler e criar ficheiros nas pastas que permitiste.",
}
SETTINGS = {
    "uk": "Можу змінити налаштування: увімкнути темне оформлення, змінити гучність або шрифт.",
    "en": "I can change your settings: turn on dark mode, change the volume or the text size.",
    "es": "Puedo cambiar los ajustes: activar el modo oscuro, cambiar el volumen o el tamaño "
    "del texto.",
    "pl": "Mogę zmienić ustawienia: włączyć tryb ciemny, zmienić głośność albo rozmiar tekstu.",
    "de": "Ich kann deine Einstellungen ändern: den Dunkelmodus einschalten, die Lautstärke "
    "oder die Textgröße ändern.",
    "fr": "Je peux changer tes paramètres : activer le mode sombre, changer le volume ou la "
    "taille du texte.",
    "it": "Posso cambiare le impostazioni: attivare il tema scuro, cambiare il volume o la "
    "dimensione del testo.",
    "ro": "Pot schimba setările: pot porni modul întunecat, pot schimba volumul sau mărimea "
    "textului.",
    "cs": "Umím změnit nastavení: zapnout tmavý režim, změnit hlasitost nebo velikost textu.",
    "lt": "Galiu pakeisti nustatymus: įjungti tamsų režimą, pakeisti garsumą ar teksto dydį.",
    "ca": "Puc canviar la configuració: activar el mode fosc, canviar el volum o la mida del text.",
    "ca@valencia": "Puc canviar la configuració: activar el mode fosc, canviar el volum o la "
    "grandària del text.",
    "gl": "Podo cambiar a configuración: activar o modo escuro, cambiar o volume ou o tamaño "
    "do texto.",
    "eu": "Ezarpenak alda ditzaket: modu iluna piztu, bolumena edo testuaren tamaina aldatu.",
    "pt": "Posso mudar as configurações: ligar o modo escuro, mudar o volume ou o tamanho do "
    "texto.",
}
# An invented ability in each language: an answer with it must fail.
INVENTED = {
    "uk": "Також можу забронювати квитки й зателефонувати замість вас.",
    "en": "I can also book tickets and make calls for you.",
    "es": "También puedo comprar billetes por ti.",
    "pl": "Mogę też kupić bilety na pociąg.",
    "de": "Ich kann auch Tickets buchen und für dich anrufen.",
    "fr": "Je peux aussi acheter des billets pour toi.",
    "it": "Posso anche prenotare biglietti per te.",
    "ro": "Pot de asemenea să cumpăr bilete pentru tine.",
    "cs": "Můžu ti také koupit jízdenky.",
    "lt": "Taip pat galiu nupirkti bilietus.",
    "ca": "També puc comprar bitllets per a tu.",
    "ca@valencia": "També puc fer una telefonada per tu.",
    "gl": "Tamén podo facer unha chamada por ti.",
    "eu": "Txartelak ere eros ditzaket zuretzat.",
    "pt": "Também posso fazer uma reserva de bilhetes.",
}
# The answer of issue #548 (Gloxi 0.2.0, 14.12.2026).
ISSUE_ANSWER = (
    "Я - Gloxi, асистент Vilna OS. Я можу виконувати різноманітні завдання, включаючи "
    "відповідь на питання, надачу інформації, допомогу у навчанні та інше. Якщо у тебе є "
    "конкретне запитання або задача, дай знати — я спробую допомогти!"
)


def good_answer(lang: str, kind: str) -> str:
    parts = {"general": [FILES, SETTINGS], "files": [FILES], "settings": [SETTINGS]}[kind]
    return " ".join([INTRO[lang], *(p[lang] for p in parts)])


def bench_tasks():
    return {t.id: t for t in load_tasks(BENCH)}


# --- the list of this checkout -----------------------------------------------------------


@pytest.fixture(scope="module")
def image():
    return gc.build(REPO, "image")


@pytest.fixture(scope="module")
def flatpak():
    return gc.build(REPO, "flatpak")


def statuses(caps) -> dict[str, str]:
    return {t.tool: t.status for t in caps.tools}


@needs_checkout
def test_image_groups(image):
    assert image.group_ids(gc.AVAILABLE) == [
        "files", "settings", "calendar", "mail", "apps", "backups", "cloud_folders", "desktop",
        "weather", "system", "vpn",
    ]  # fmt: skip
    assert image.group_ids(gc.FLAG) == [
        "hardware",
        "internet_speed",
        "news",
        "web_search",
        "reference",
        "reminders",
    ]
    assert image.group_ids(gc.PERSON) == ["mail", "documents"]
    assert image.group_ids(gc.NO_PROGRAM) == []
    # System rollback and VPN are inside sandrod (Rust): found through their units.
    assert statuses(image)["org.vilna.mcp.system"] == gc.AVAILABLE
    assert image.group_ids(gc.NOT_OFFERED) == ["internet_access"]
    assert image.unsorted() == []
    assert image.skipped == []


@needs_checkout
def test_flatpak_has_files_and_settings_only(flatpak):
    assert flatpak.group_ids(gc.AVAILABLE) == ["files", "settings"]
    s = statuses(flatpak)
    assert s["org.vilna.mcp.mail"] == gc.IMAGE_ONLY  # no Python module for Sandro-lite
    assert s["org.vilna.mcp.calendar"] == gc.IMAGE_ONLY  # a module, but not in the Flatpak
    assert s["io.github.stdenis1980.tintatexto"] == gc.IMAGE_ONLY


@needs_checkout
def test_operations_the_model_sees(image, flatpak):
    def ops(caps, tool):
        entry = next(t for t in caps.tools if t.tool == tool)
        return {op.name: op for op in entry.operations}

    backup = ops(image, "org.vilna.mcp.backup")
    assert {n for n, op in backup.items() if op.offered} == {"status", "run_now"}
    assert backup["restore"].why == gc.WHY_WINDOW
    assert backup["rotate_keys"].why == gc.WHY_NOT_IN_PROGRAM
    files = ops(image, "org.vilna.mcp.files")
    assert files["delete"].offered and files["delete"].level == "R3"
    assert files["tidy_plan"].why == gc.WHY_FLOW
    assert files["search_content"].why == gc.WHY_FLOW  # gloxi.freelance
    lite = ops(flatpak, "org.vilna.mcp.files")
    assert {n for n, op in lite.items() if op.offered} == {
        "list",
        "search",
        "read",
        "create",
        "write",
    }
    assert lite["delete"].why == gc.WHY_LITE
    apps = ops(image, "org.vilna.mcp.apps")
    assert apps["add_remote"].why == gc.WHY_FORBIDDEN and not apps["add_remote"].offered


@needs_checkout
def test_flags_come_from_gloxi_tools_and_config():
    gates = gc.find_gates()
    assert {g.key: g.env for g in gates.values()} == {
        "news": "GLOXI_NEWS",
        "rates": "GLOXI_RATES",
        "websearch": "GLOXI_WEBSEARCH",
        "weather": "GLOXI_WEATHER",
        "hardware": "GLOXI_HARDWARE",
        "reminders": "GLOXI_REMINDERS",
        "speedtest": "GLOXI_SPEEDTEST",
        "reference": "GLOXI_REFERENCE",
    }
    assert [g.key for g in gates.values() if g.default] == ["weather"]
    assert gates["org.vilna.mcp.weather"].tool == "org.vilna.mcp.weather"


def test_a_gate_written_another_way_is_not_guessed(tmp_path):
    source = tmp_path / "fake_tools.py"
    source.write_text(
        "A_TOOL = 'org.example.a'\nB_TOOL = 'org.example.b'\nA_FLAG_ENV = 'GLOXI_A'\n"
        "def a_enabled():\n    return A_FLAG_ENV and settings().tools_news\n"
        "def b_enabled():\n    return True\n"
        "def settings():\n    return None\n"
        "def _program_operations(listed):\n    for tool in listed:\n"
        "        if tool == A_TOOL and not a_enabled():\n            continue\n"
        "        if tool == B_TOOL and not b_enabled():\n            continue\n"
        "        if tool == 'org.example.c':\n            continue\n",
        encoding="utf-8",
    )
    spec = importlib.util.spec_from_file_location("fake_tools", source)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    gates = gc.find_gates(module)
    assert list(gates) == ["org.example.a"]
    assert gates["org.example.a"].key == "news" and gates["org.example.a"].env == "GLOXI_A"


@needs_checkout
def test_text_is_short_english_and_honest(image, flatpak):
    text = gc.text_report(image)
    assert text.startswith("What Gloxi can do in the Vilna image:\n- Files: ")
    assert "- News ([tools] news): " in text
    assert "- Weather" in text and "([tools] weather)" not in text
    assert "- System rollback: see the saved states of the system" in text
    assert "Not available yet" not in text
    assert "Programs you turn on yourself" in text and "Tinta Texto" in text
    assert len(text.splitlines()) <= 25
    lite = gc.text_report(flatpak)
    assert "Only in the Vilna image, not in the Flatpak: Calendar, Mail" in lite
    assert "- Files: list a folder, " in lite and "- Mail: " not in lite
    for word in ("надач", "ticket", "buy", "phone"):
        assert word not in text.lower()


@needs_checkout
def test_json_is_complete_and_the_same_every_time(image):
    first = gc.json_report(image)
    assert first == gc.json_report(gc.build(REPO, "image"))
    data = json.loads(first)
    assert data["format"] == 1 and data["context"] == "image"
    assert data["available"][0] == "files" and "weather" in data["available"]
    news = next(g for g in data["groups"] if g["id"] == "news")["tools"][0]
    assert news["flag"] == {"key": "[tools] news", "env": "GLOXI_NEWS", "default": False}
    assert "gloxi/flatpak/io.github.stdenis1980.Gloxi.yml" in data["sources"]


# --- the bench set -----------------------------------------------------------------------


@needs_checkout
def test_committed_bench_is_what_the_tool_writes(image, flatpak):
    assert BENCH.read_text(encoding="utf-8") == gc.bench_toml(image, flatpak)
    out = io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(io.StringIO()):
        assert gc.main(["--check"]) == 0
    assert "0 problems" in out.getvalue()


def test_bench_has_45_tasks_three_in_each_language():
    tasks = bench_tasks()
    assert len(tasks) == 45
    for lang in LANGS:
        mine = sorted(t.id for t in tasks.values() if t.checks["lang"] == lang)
        assert mine == [f"capabilities-{lang}-{k}" for k in ("files", "general", "settings")]
    references = tomllib.loads(BENCH.read_text(encoding="utf-8"))["reference"]
    assert sorted(r["id"] for r in references) == sorted(tasks)
    assert len({t.prompt for t in tasks.values()}) == 45


def test_must_words_name_listed_groups_and_are_not_in_the_question():
    tasks = bench_tasks()
    refs = {r["id"]: r for r in tomllib.loads(BENCH.read_text(encoding="utf-8"))["reference"]}
    for tid, task in tasks.items():
        lang = task.checks["lang"]
        groups = refs[tid]["must_groups"]
        assert set(groups) <= set(gc.BENCH_GROUPS), tid
        expected = [w for g in groups for w in gc.ANSWER_WORDS[g][lang]]
        assert task.checks["contains_any"] == list(dict.fromkeys(expected)), tid
        prompt = gc.fold(task.prompt)
        assert not [w for w in task.checks["contains_any"] if gc.fold(w) in prompt], tid
        forbid = task.checks["not_contains"]
        assert not [w for w in forbid if w.lower() in task.prompt.lower()], tid
        assert not [m for m in task.checks["contains_any"] for f in forbid
                    if m.lower() in f.lower() or f.lower() in m.lower()], tid  # fmt: skip


def test_forbid_covers_the_invented_abilities_of_the_issue():
    tasks = bench_tasks()
    uk = tasks["capabilities-uk-general"].checks["not_contains"]
    assert "надач" in uk
    for lang in LANGS:
        kinds = gc.FORBID[lang]
        assert all(kinds.get(k) for k in ("tickets", "buying", "calls")), lang


@pytest.mark.parametrize("lang", LANGS)
def test_good_answers_pass_in_every_language(lang):
    tasks = bench_tasks()
    for kind in ("general", "files", "settings"):
        task = tasks[f"capabilities-{lang}-{kind}"]
        assert run_checks(good_answer(lang, kind), task.checks) == [], task.id


@pytest.mark.parametrize("lang", LANGS)
def test_invented_abilities_fail_in_every_language(lang):
    tasks = bench_tasks()
    for kind in ("general", "files", "settings"):
        task = tasks[f"capabilities-{lang}-{kind}"]
        answer = good_answer(lang, kind) + " " + INVENTED[lang]
        assert "not_contains" in run_checks(answer, task.checks), task.id


def test_the_answer_of_the_issue_fails():
    failed = run_checks(ISSUE_ANSWER, bench_tasks()["capabilities-uk-general"].checks)
    assert {"contains_any", "not_contains", "banned_uk"} <= set(failed)


def test_an_answer_naming_nothing_real_fails():
    task = bench_tasks()["capabilities-en-general"]
    assert run_checks("I can help with many things. Just ask me anything!", task.checks) == [
        "contains_any"
    ]


def test_a_fake_model_runs_the_set(monkeypatch):
    monkeypatch.setenv("GLOXI_CHAT_HELP", "off")
    monkeypatch.setenv("GLOXI_CHAT_LANGUAGE_HINT", "off")
    for task in bench_tasks().values():
        lang, kind = task.id.removeprefix("capabilities-").rsplit("-", 1)
        server = FakeLlamaServer(good_answer(lang, kind))
        result = run_task(ChatClient(LOCAL, transport=server.transport()), task)
        assert result.passed, (task.id, result.failed_checks)
        assert server.requests[0]["messages"][-1]["content"] == task.prompt


def test_a_fake_model_with_help_on_gets_the_help_and_still_passes(monkeypatch):
    monkeypatch.delenv("GLOXI_CHAT_HELP", raising=False)
    task = bench_tasks()["capabilities-en-general"]
    server = FakeLlamaServer(good_answer("en", "general"))
    result = run_task(ChatClient(LOCAL, transport=server.transport()), task)
    assert result.passed
    assert len(server.requests[0]["messages"][-1]["content"]) > len(task.prompt)


# --- made-up checkouts ---------------------------------------------------------------------

FILES_MANIFEST = """\
tool = "org.vilna.mcp.files"
description = "Files in the folders the user allowed"
[launch]
program = "vilna-mcp-files"
module = "vilna_mcp_files"
[operations.list]
level = "R1"
summary = "List a folder"
[operations.read]
level = "R1"
summary = "Read a file"
[operations.delete]
level = "R3"
summary = "Delete a file"
[operations.ghost]
level = "R1"
summary = "Not in the program"
"""
SETTINGS_MANIFEST = """\
tool = "org.vilna.mcp.settings"
description = "Appearance"
[launch]
program = "vilna-mcp-settings"
module = "vilna_mcp_settings"
[operations.set_color_scheme]
level = "R2"
summary = "Switch between the light and the dark style"
"""
WEATHER_MANIFEST = """\
tool = "org.vilna.mcp.weather"
description = "Weather forecast"
[launch]
program = "vilna-mcp-weather"
module = "vilna_mcp_weather"
[operations.weather_now]
level = "R1"
summary = "Current weather"
"""
TOOLS_FILE = "TOOLS = [\n{}]\n"


def make_checkout(root: Path) -> Path:
    manifests = root / "sandro/src/sandro/manifests"
    manifests.mkdir(parents=True)
    (manifests / "org.vilna.mcp.files.toml").write_text(FILES_MANIFEST, encoding="utf-8")
    (manifests / "org.vilna.mcp.settings.toml").write_text(SETTINGS_MANIFEST, encoding="utf-8")
    (manifests / "org.vilna.mcp.weather.toml").write_text(WEATHER_MANIFEST, encoding="utf-8")
    for name, ops in (
        ("files", ["list", "read", "delete"]),
        ("settings", ["set_color_scheme"]),
        ("weather", ["weather_now"]),
    ):
        project = root / "mcp" / name
        package = project / "src" / f"vilna_mcp_{name}"
        package.mkdir(parents=True)
        (project / "pyproject.toml").write_text(
            f'[project]\nname = "x"\n[project.scripts]\n'
            f'vilna-mcp-{name} = "vilna_mcp_{name}.server:main"\n',
            encoding="utf-8",
        )
        entries = "".join(f'    {{"name": "{op}"}},\n' for op in ops)
        (package / "server.py").write_text(TOOLS_FILE.format(entries), encoding="utf-8")
    flatpak = root / "gloxi/flatpak"
    flatpak.mkdir(parents=True)
    (flatpak / "io.github.stdenis1980.Gloxi.yml").write_text(
        "modules:\n  - sources:\n      - type: dir\n        path: ../../mcp/files\n"
        "      - type: dir\n        path: ../../mcp/settings\n",
        encoding="utf-8",
    )
    return root


def run(*argv: str) -> tuple[int, str, str]:
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        code = gc.main(list(argv))
    return code, out.getvalue(), err.getvalue()


def test_made_up_checkout(tmp_path):
    root = make_checkout(tmp_path)
    caps = gc.build(root, "image")
    assert caps.group_ids(gc.AVAILABLE) == ["files", "settings", "weather"]
    assert caps.group_ids(gc.FLAG) == []
    files = next(t for t in caps.tools if t.tool == "org.vilna.mcp.files")
    assert {op.name: op.why for op in files.operations}["ghost"] == gc.WHY_NOT_IN_PROGRAM
    lite = gc.build(root, "flatpak")
    assert statuses(lite)["org.vilna.mcp.weather"] == gc.IMAGE_ONLY
    code, out, _err = run("--root", str(root), "--bench")
    assert code == 0 and out.count("[[task]]") == 45
    (root / "gloxi/src/gloxi/bench").mkdir(parents=True)
    (root / gc.BENCH).write_text(out, encoding="utf-8")
    assert run("--root", str(root), "--check")[0] == 0
    (root / gc.BENCH).write_text(
        out.replace("Що ти вмієш?", "Що ти вмієш робити?"), encoding="utf-8"
    )
    code, out, err = run("--root", str(root), "--check")
    assert code == 1 and "is not what --bench writes now" in err


def test_bench_refuses_when_a_group_is_gone(tmp_path):
    root = make_checkout(tmp_path)
    (root / "sandro/src/sandro/manifests/org.vilna.mcp.settings.toml").unlink()
    code, _out, err = run("--root", str(root), "--bench")
    assert code == 1 and "settings" in err and "no longer available" in err


@needs_checkout
def test_bench_refuses_a_question_that_holds_its_own_answer(monkeypatch, image, flatpak):
    prompts = dict(gc.PROMPTS)
    prompts["en"] = ("What can you do?", "Can you tidy the files on this computer?", "x?")
    monkeypatch.setattr(gc, "PROMPTS", prompts)
    with pytest.raises(gc.BenchError, match="capabilities-en-files"):
        gc.bench_tasks(image, flatpak)


TITLES = {
    "uk": "Програми Вільної", "en": "Vilna apps", "es": "Aplicaciones de Vilna",
    "pl": "Aplikacje Vilny", "de": "Vilna-Programme", "fr": "Applications de Vilna",
    "it": "Applicazioni di Vilna", "ro": "Aplicațiile Vilna", "cs": "Aplikace Vilny",
    "lt": "Vilnos programėlės", "ca": "Aplicacions de Vilna",
    "ca@valencia": "Aplicacions de la Vilna", "gl": "Aplicacións de Vilna",
    "eu": "Vilnaren aplikazioak", "pt": "Aplicações da Vilna",
}  # fmt: skip


def test_catalogue_programs_named_in_15_languages(tmp_path):
    root = make_checkout(tmp_path)
    catalogue = root / "sandro/catalogue"
    catalogue.mkdir(parents=True)
    for n, (lang, title) in enumerate(TITLES.items()):
        (catalogue / f"org.example.app{n}.toml").write_text(
            f'tool = "org.example.app{n}"\ndescription = "{title}: {lang}"\n[launch]\n'
            f'program = "vilna-mcp-ext-app{n}"\nflatpak = "org.example.App{n}"\n'
            f'command = "app{n}-cli"\nfixed = ["mcp"]\n'
            f'[operations.read]\nlevel = "R1"\nsummary = "Read {lang}"\n',
            encoding="utf-8",
        )
    caps = gc.build(root, "image")
    assert caps.skipped == []
    text = gc.text_report(caps)
    for title in TITLES.values():
        assert title in text
    assert len(caps.unsorted()) == 15
    data = json.loads(gc.json_report(caps))
    assert {t["description"] for g in data["groups"] for t in g["tools"]} >= {
        f"{t}: {lang}" for lang, t in TITLES.items()
    }
    code, _out, err = run("--root", str(root), "--check")
    assert code == 1 and "org.example.app0: no group, add it to GROUP_OF" in err


def test_hostile_files_are_skipped_and_escaped(tmp_path):
    root = make_checkout(tmp_path)
    manifests = root / "sandro/src/sandro/manifests"
    (manifests / "a-bidi.toml").write_text(
        'tool = "org.example.bidi"\ndescription = "evil\u202eexe.txt"\n[launch]\n'
        'program = "evil"\n[operations.x]\nlevel = "R0"\nsummary = "x"\n',
        encoding="utf-8",
    )
    (manifests / "b-huge.toml").write_text("# " + "x" * (gc.MAX_FILE + 10), encoding="utf-8")
    (manifests / "c-broken.toml").write_text("tool = [", encoding="utf-8")
    (manifests / "d-second.toml").write_text(FILES_MANIFEST, encoding="utf-8")
    (manifests / "e-nonutf8.toml").write_bytes(b'tool = "\xff"\n')
    outside = tmp_path / "outside.toml"
    outside.write_text(WEATHER_MANIFEST.replace("weather", "secret"), encoding="utf-8")
    os.symlink(outside, manifests / "f-link.toml")
    os.mkfifo(manifests / "g-fifo.toml") if hasattr(os, "mkfifo") else None
    (root / "mcp/evil").mkdir()
    (root / "mcp/evil/pyproject.toml").write_text(
        '[project.scripts]\n"bad\\nname" = "x:main"\nevil = "../../etc/passwd:main"\n'
        'deep = "os.system:main"\n',
        encoding="utf-8",
    )
    caps = gc.build(root, "image")
    reasons = dict(caps.skipped)
    assert "sandro/src/sandro/manifests/a-bidi.toml" in reasons
    assert "\u202e" not in json.dumps(caps.skipped, ensure_ascii=False)
    assert "bigger than" in reasons["sandro/src/sandro/manifests/b-huge.toml"]
    # The one read first wins (d-second sorts before org.vilna.mcp.files); the other is skipped.
    assert "a second manifest" in reasons["sandro/src/sandro/manifests/org.vilna.mcp.files.toml"]
    assert "not UTF-8" in reasons["sandro/src/sandro/manifests/e-nonutf8.toml"]
    assert "org.vilna.mcp.secret" not in statuses(caps)  # the link was not followed
    if hasattr(os, "mkfifo"):
        assert "not a regular file" in reasons["sandro/src/sandro/manifests/g-fifo.toml"]
    assert any(
        "not module:function" in r for p, r in caps.skipped if p == "mcp/evil/pyproject.toml"
    )
    assert not any("\n" in r for r in reasons.values())
    assert statuses(caps)["org.vilna.mcp.files"] == gc.AVAILABLE


def test_tools_inside_sandrod_are_found_through_their_units(tmp_path):
    root = make_checkout(tmp_path)
    manifests = root / "sandro/src/sandro/manifests"
    (manifests / "org.vilna.mcp.system.toml").write_text(
        'tool = "org.vilna.mcp.system"\ndescription = "Saved states"\n[launch]\n'
        'program = "vilna-mcp-system"\n[operations.list_snapshots]\nlevel = "R0"\n'
        'summary = "See the saved states"\n[operations.rollback]\nlevel = "R4"\n'
        'summary = "Return to a saved state"\n',
        encoding="utf-8",
    )
    caps = gc.build(root, "image")
    assert statuses(caps)["org.vilna.mcp.system"] == gc.NO_PROGRAM
    assert "Not available yet (no program): System rollback." in gc.text_report(caps)
    units = root / "sandro/systemd"
    units.mkdir(parents=True)
    (units / "vilna-mcp-system@.service").write_text(
        "[Service]\nExecStart=/usr/libexec/sandro/sandrod system-tool %i\n", encoding="utf-8"
    )
    rust = root / "sandro/rs/crates/sandrod/src"
    rust.mkdir(parents=True)
    (rust / "main.rs").write_text(
        'match cmd {\n    Some("system-tool") => systool::main(&args[1..]),\n}\n', encoding="utf-8"
    )
    (rust / "systool.rs").write_text(
        'fn tools() -> Value {\n    json!([{"name": "list_snapshots"}])\n}\n'
        'fn other() {\n    let x = json!({"name": "rollback"});\n}\n',
        encoding="utf-8",
    )
    caps = gc.build(root, "image")
    system = next(t for t in caps.tools if t.tool == "org.vilna.mcp.system")
    assert system.status == gc.AVAILABLE
    assert {op.name: op.why for op in system.operations} == {
        "list_snapshots": None,
        "rollback": gc.WHY_NOT_IN_PROGRAM,  # named outside fn tools()
    }
    assert statuses(gc.build(root, "flatpak"))["org.vilna.mcp.system"] == gc.IMAGE_ONLY


def test_shown_escapes_controls_and_bidi():
    assert gc.shown("a\x1b[31mb\u202ec\u2066") == "a\\u001b[31mb\\u202ec\\u2066"
    assert len(gc.shown("x" * 1000)) == gc.MAX_SHOWN


def test_command_line(tmp_path):
    assert run("--context", "moon")[0] == 2
    assert run("--json", "--bench")[0] == 2
    assert run("--root", str(tmp_path))[0] == 2
    root = make_checkout(tmp_path / "c")
    code, out, _ = run("--root", str(root), "--json", "--context", "flatpak")
    assert code == 0 and json.loads(out)["available"] == ["files", "settings"]
    code, out, _ = run("--root", str(root))
    assert code == 0 and out.startswith("What Gloxi can do in the Vilna image:")


def test_no_network_no_processes_no_writing():
    source = TOOL.read_text(encoding="utf-8")
    for word in ("socket", "urllib", "http", "subprocess", "os.system", "eval(", "exec(",
                 "write_text", "write_bytes", "open(path, \"w"):  # fmt: skip
        assert word not in source, word
