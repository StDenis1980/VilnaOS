# SPDX-License-Identifier: GPL-3.0-or-later
"""#1116: a request to move or sort files moves them; it never ends in a delete."""

import json
from pathlib import Path

import pytest
from test_tools import Connector, FakeSandro, args, tools

from gloxi import move_guard as mg


@pytest.mark.parametrize(
    ("wanted", "text"),
    [
        (mg.MOVE, "Перемісти ці два файли в теку Архів"),
        (mg.MOVE, "Впорядкуй мені документи по теках"),
        (mg.MOVE, "Перенеси звіт.txt до теки 2026, нічого не видаляй"),
        (mg.MOVE, "Не видаляй, а поклади в Архів"),
        (mg.MOVE, "Move a.txt and b.txt into the Old folder"),
        (mg.MOVE, "Sort my files, but don't delete anything"),
        (mg.MOVE, "Mueve los dos archivos a la carpeta Archivo"),
        (mg.MOVE, "Mou els fitxers a la carpeta Arxiu"),
        (mg.MOVE, "Verschiebe die Dateien in den Ordner Archiv"),
        (mg.MOVE, "Przenieś pliki do folderu Archiwum"),
        (mg.MOVE, "Déplace ces fichiers dans le dossier Archives"),
        (mg.MOVE, "Přesuň soubory do složky Archiv"),
        (mg.MOVE, "Не треба видаляти ці файли"),
        (mg.DELETE, "Видали a.txt"),
        (mg.DELETE, "Перемісти a.txt у кошик"),
        (mg.DELETE, "Старі перемісти в Архів, а копії видали"),
        (mg.DELETE, "Delete the old draft"),
        (mg.DELETE, "Șterge fișierul vechi"),
        (None, "Прочитай a.txt"),
        (None, "Так, зроби це"),
        (None, "Переклади a.txt англійською"),
    ],
)
def test_what_a_message_asks(wanted, text):
    assert mg.asked(text) == wanted


FILES = "org.vilna.mcp.files"
DOCS = "/home/u/Documents"


def files_tools():
    operations = [{"name": n} for n in ("list", "read", "move", "delete")]
    conn = Connector(FakeSandro(listed=[{"tool": FILES, "operations": operations}]))
    return tools(conn), conn


def called(conn):
    return [c for h in conn.made[:1] for c in h.calls]


def test_the_model_is_offered_a_move_of_one_file():
    t, _ = files_tools()
    names = [d["function"]["name"] for d in t.definitions()]
    assert "files_move" in names and "files_move" in t.prompt()


@pytest.mark.parametrize("to", ["Архів", f"{DOCS}/Архів", f"{DOCS}/Архів/a.txt"])
def test_a_move_goes_to_sandro_as_a_move_with_every_path_declared(to):
    t, conn = files_tools()
    t.definitions()
    raw = args(path=f"{DOCS}/a.txt", to_folder=to, reason="r")
    assert t.call("files_move", raw, user_turn=1).status == "done"
    (call,) = called(conn)
    assert call["operation"] == "move"
    assert call["arguments"] == {
        "folder": DOCS,
        "sources": [f"{DOCS}/a.txt"],
        "destinations": [f"{DOCS}/Архів/a.txt"],
    }
    declared = {Path(f"{DOCS}{p}").as_uri() for p in ("", "/a.txt", "/Архів/a.txt")}
    assert set(call["resources"]) == declared


@pytest.mark.parametrize("to", ["", DOCS, "/home/u/Downloads", "Архів/2026", ".."])
def test_a_move_elsewhere_asks_nothing_and_says_so(to):
    t, conn = files_tools()
    t.definitions()
    raw = args(path=f"{DOCS}/a.txt", to_folder=to, reason="r")
    out = t.call("files_move", raw, user_turn=1)
    assert out.status == "error" and called(conn) == []


def test_delete_after_a_request_to_move_never_reaches_sandro():
    t, conn = files_tools()
    t.definitions()
    raw = args(path=f"{DOCS}/a.txt", reason="r")
    for said in ("Перемісти a.txt і b.txt в Архів", "Так, давай"):
        t.heard(said)
        out = t.call("files_delete", raw, user_turn=1)
        assert out.status == "error"
        assert "nothing was deleted" in json.loads(out.for_model)["message"].lower()
    assert called(conn) == []
    t.heard("А тепер видали a.txt")
    assert t.call("files_delete", raw, user_turn=2).status == "done"


def test_a_new_conversation_forgets_the_request_to_move():
    t, conn = files_tools()
    t.heard("Move a.txt to Old")
    t.reset()
    t.definitions()
    raw = args(path=f"{DOCS}/a.txt", reason="r")
    assert t.call("files_delete", raw, user_turn=1).status == "done"
