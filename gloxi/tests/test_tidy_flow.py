# SPDX-License-Identifier: GPL-3.0-or-later
"""«Tidy up Downloads» as fixed steps (gloxi.tidy_flow): all folders and files are invented."""

import pytest
from test_tools import Connector, FakeSandro

from gloxi import tidy_flow
from gloxi.tools import FileTools

pytest.importorskip("sandro")


def listed(*ops):
    return [
        {
            "tool": "org.vilna.mcp.files",
            "description": "Files",
            "operations": [{"name": n, "summary": n, "level": "R1"} for n in ops],
        }
    ]


class Scripted(FakeSandro):
    def __init__(self, tmp, *, move_answer=None, ops=("list", "tidy_plan", "move")):
        super().__init__(listed=listed(*ops))
        d = tmp / "Downloads"
        self.plan = {
            "path": str(d),
            "moves": [
                {
                    "from": str(d / "a.pdf"),
                    "to": str(d / "Documents/a.pdf"),
                    "category": "Documents",
                },
                {"from": str(d / "b.jpg"), "to": str(d / "Images/b.jpg"), "category": "Images"},
                {
                    "from": str(d / "b (1).jpg"),
                    "to": str(d / "Duplicates/b (1).jpg"),
                    "category": "Duplicates",
                },
            ],
            "duplicates": [{"keep": str(d / "b.jpg"), "copies": [str(d / "b (1).jpg")], "size": 1}],
            "old_installers": [{"path": str(d / "app.deb"), "size": 1, "days_old": 300}],
            "left_in_place": 2,
            "truncated": False,
        }
        self.move_answer = move_answer

    def request_action(self, **kw):
        self.calls.append(kw)
        ok = {"decision": "allowed", "code": "allowed", "message": "ok"}
        if kw["operation"] == "tidy_plan":
            return {**ok, "result": self.plan, "keros": {"findings": []}}
        return self.move_answer or {**ok, "result": {"moved": 3, "backup_id": "abc"}}


@pytest.fixture
def setup(tmp_path):
    (tmp_path / "Downloads").mkdir()

    def make(**kw):
        sandro = Scripted(tmp_path, **kw)
        t = FileTools(Connector(sandro), [tmp_path], home=tmp_path)
        return sandro, t

    return make


def run(t, text="Tidy up Downloads"):
    return "".join(tidy_flow.TidyFlow(t, user_turn=1).run(text))


def test_plan_is_told_then_exactly_that_plan_is_moved(setup):
    sandro, t = setup()
    out = run(t)
    assert [c["operation"] for c in sandro.calls] == ["tidy_plan", "move"]
    move = sandro.calls[1]
    assert move["arguments"]["sources"] == [m["from"] for m in sandro.plan["moves"]]
    assert move["arguments"]["destinations"] == [m["to"] for m in sandro.plan["moves"]]
    # Sandro is told every file it will touch, so its window can list them.
    assert len(move["resources"]) == 1 + 2 * 3
    assert "3" in out and "app.deb" in out
    assert sandro.plan["moves"][0]["from"] in " ".join(move["arguments"]["sources"])


def test_nothing_is_deleted_by_the_flow(setup):
    sandro, t = setup()
    run(t)
    assert {c["operation"] for c in sandro.calls} <= {"tidy_plan", "move"}


def test_a_refusal_is_told_and_nothing_else_is_tried(setup):
    sandro, t = setup(move_answer={"decision": "denied", "code": "denied_user", "message": "no"})
    out = run(t)
    assert [c["operation"] for c in sandro.calls] == ["tidy_plan", "move"]
    assert "Nothing was moved" in out and "Done" not in out


def test_an_empty_plan_moves_nothing(setup):
    sandro, t = setup()
    sandro.plan["moves"] = []
    run(t)
    assert [c["operation"] for c in sandro.calls] == ["tidy_plan"]


def test_it_is_not_offered_when_sandro_does_not_list_the_operations(setup):
    _, t = setup(ops=("list", "read"))
    assert not tidy_flow.wants(t, "Tidy up Downloads")


@pytest.mark.parametrize(
    "text",
    [
        "Tidy up Downloads",
        "Розібрати Завантаження",
        "Ordena mis descargas",
        "Uporządkuj pobrane pliki w Downloads",
        "Räum meinen Downloads-Ordner auf",
        "Range mes téléchargements",
        "Riordina i download",
        "Ordonează descărcările",
        "Ukliď stažené soubory",
        "Sutvarkyk atsisiuntimus",
        "Endreça les descàrregues",
        "Ordena os meus downloads",
        "Antolatu nire deskargak",
        "Arruma as minhas transferências",
    ],
)
def test_the_request_is_understood_in_the_main_languages(setup, text):
    _, t = setup()
    assert tidy_flow.wants(t, text)


@pytest.mark.parametrize(
    "text", ["What do I have today?", "Download the newest Firefox", "Tidy my desk"]
)
def test_other_requests_are_not_taken(setup, text):
    _, t = setup()
    assert not tidy_flow.wants(t, text)


def test_the_folder_comes_from_the_users_dirs(tmp_path):
    (tmp_path / ".config").mkdir()
    (tmp_path / ".config/user-dirs.dirs").write_text('XDG_DOWNLOAD_DIR="$HOME/Prenosi"\n')
    assert tidy_flow.download_dir(tmp_path) == tmp_path / "Prenosi"
    assert tidy_flow.download_dir(tmp_path / "nobody") == tmp_path / "nobody" / "Downloads"


def test_files_left_because_they_are_fresh_are_not_hidden(setup):
    sandro, t = setup()
    sandro.plan["moves"] = []
    sandro.plan["recent_files"] = 4
    out = run(t)
    assert "4" in out and "already tidy" not in out
