# SPDX-License-Identifier: GPL-3.0-or-later
"""«Tidy up Downloads» as fixed steps (gloxi.tidy_flow): all folders and files are invented."""

import json
from pathlib import Path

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
        self.asked_folders = []
        self.folder_answer = {"code": "done", "restart_needed": True}
        self.released: list[str] = []
        self.portal_released = True

    def allow_folder(self, path, reason=""):
        self.asked_folders.append((path, reason))
        if isinstance(self.folder_answer, Exception):
            raise self.folder_answer
        return self.folder_answer

    def release_folder(self, path):
        self.released.append(path)
        return {"path": path, "forgotten": True, "portal_released": self.portal_released}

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


# -- Downloads is not allowed yet: the person is asked (decision of 9.12.2026) --------


@pytest.fixture
def unallowed(tmp_path):
    """No folder allowed; a new Sandro connection for each call, as in real life."""
    (tmp_path / "Downloads").mkdir()
    sandro = Scripted(tmp_path)
    t = FileTools(Connector(sandro), [], home=tmp_path)
    t.restart_sandro = lambda: None
    return sandro, t, tmp_path


def test_downloads_is_asked_for_and_then_tidied(unallowed):
    sandro, t, home = unallowed
    assert tidy_flow.wants(t, "Tidy up Downloads")
    out = run(t)
    assert [path for path, _ in sandro.asked_folders] == [str(home / "Downloads")]
    assert [c["operation"] for c in sandro.calls] == ["tidy_plan", "move"]
    # The person is told before the question, and the tidying follows.
    assert out.index("cannot see your Downloads") < out.index("Done")
    assert t.roots == (home / "Downloads",)


def test_nothing_is_read_when_the_person_says_no(unallowed):
    sandro, t, _ = unallowed
    sandro.folder_answer = {"code": "denied_user", "restart_needed": False}
    out = run(t)
    assert sandro.calls == [] and t.roots == ()
    assert "Nothing was changed" in out


def test_no_answer_is_not_told_as_a_no(unallowed):
    sandro, t, _ = unallowed
    sandro.folder_answer = {"code": "denied_timeout", "restart_needed": False}
    assert "in time" in run(t) and sandro.calls == []


def test_a_folder_sandro_never_offers_is_said_in_words(unallowed):
    from sandro.client import SandroError

    sandro, t, _ = unallowed
    sandro.folder_answer = SandroError(-32602, "hidden folders")
    out = run(t)
    assert "could not get access" in out and sandro.calls == [] and t.roots == ()


def test_a_yes_that_needs_a_restart_the_app_cannot_do_is_told(unallowed):
    sandro, t, _ = unallowed
    t.restart_sandro = None
    out = run(t)
    assert "restarted" in out and sandro.calls == []


def test_sandro_is_restarted_so_that_the_files_program_sees_the_folder(unallowed):
    _, t, _ = unallowed
    restarted = []
    t.restart_sandro = lambda: restarted.append(1)
    run(t)
    assert restarted == [1]


def test_a_home_gloxi_cannot_look_into_is_left_to_the_files_program(unallowed, monkeypatch):
    # gloxid is another user than the person (#1041).
    def refused(self):
        raise PermissionError(13, "Permission denied")

    sandro, t, _ = unallowed
    sandro.folder_answer = {"code": "done", "restart_needed": False}
    monkeypatch.setattr(tidy_flow.Path, "is_dir", refused)
    assert "Done" in run(t)
    assert [c["operation"] for c in sandro.calls] == ["tidy_plan", "move"]


def test_the_downloads_folder_is_asked_for_by_its_own_name(unallowed):
    # gloxid cannot read user-dirs.dirs: Sandro knows what the folder is called (#1049).
    sandro, t, home = unallowed
    sandro.download_dir = lambda: str(home / "Завантаження")
    (home / "Завантаження").mkdir()
    run(t)
    assert [path for path, _ in sandro.asked_folders] == [str(home / "Завантаження")]


def test_documents_follow_the_name_sandro_knows(tmp_path):
    # ~/Documents is «Документи» for this person, and only Sandro can tell (#1052).
    sandro = Scripted(tmp_path)
    new, old = tmp_path / "Документи", tmp_path / "Documents"
    sandro.documents_dirs = lambda: [str(new), str(old)]
    t = FileTools(Connector(sandro), [tmp_path / "Documents"], home=tmp_path)
    t.offered()
    assert t.roots == (new, old)


def test_a_file_left_in_the_old_documents_is_found(tmp_path):
    # «Update names» at login leaves the files in Documents (#1052).
    new, old = tmp_path / "Документи", tmp_path / "Documents"

    class Renamed(Scripted):
        def documents_dirs(self):
            return [str(new), str(old)]

        def request_action(self, **kw):
            if str(old) in kw["arguments"]["path"]:
                return {"decision": "allowed", "code": "allowed", "result": {"text": "minutes"}}
            return {"decision": "allowed", "code": "tool_error", "message": "no such file"}

    t = FileTools(
        Connector(Renamed(tmp_path, ops=("read",))), [tmp_path / "Documents"], home=tmp_path
    )
    t.offered()
    outcome = t.call("files_read", json.dumps({"path": "note.txt"}), user_turn=1)
    assert outcome.status == "done" and outcome.path == str(old / "note.txt")


def test_in_a_sandbox_the_person_picks_the_folder_first(unallowed):
    sandro, t, home = unallowed
    picked = home / "Downloads"
    seen = []
    t.folder_picker = lambda wanted: (seen.append(wanted), picked)[1]
    run(t)
    assert seen == [home / "Downloads"]
    assert [p for p, _ in sandro.asked_folders] == [str(picked)]


def test_another_folder_than_downloads_is_never_given(unallowed):
    sandro, t, home = unallowed
    (home / "Music").mkdir()
    t.folder_picker = lambda wanted: home / "Music"
    out = run(t)
    assert sandro.asked_folders == [] and sandro.calls == [] and t.roots == ()
    assert "not the Downloads folder" in out


def test_cancelling_the_chooser_asks_sandro_nothing(unallowed):
    sandro, t, _ = unallowed
    t.folder_picker = lambda wanted: None
    run(t)
    assert sandro.asked_folders == [] and sandro.calls == []


def test_a_folder_picked_in_a_sandbox_counts_as_downloads():
    from pathlib import Path

    t = FileTools(Connector(FakeSandro()), [Path("/run/user/1000/doc/3f9a1c/Downloads")])
    wanted = Path("/home/u/Downloads")
    assert tidy_flow.allowed_downloads(t, wanted) == Path("/run/user/1000/doc/3f9a1c/Downloads")
    other = FileTools(Connector(FakeSandro()), [Path("/home/u/Documents/Downloads")])
    assert tidy_flow.allowed_downloads(other, wanted) is None


def test_no_sandro_means_no_asking(tmp_path):
    t = FileTools(Connector(Scripted(tmp_path)), [], available=lambda: False, home=tmp_path)
    assert not tidy_flow.wants(t, "Tidy up Downloads")


def test_a_path_spelled_another_way_is_still_in_the_allowed_folder(tmp_path):
    # The portal folder /run/user/<uid>/doc/… leads to /run/flatpak/doc/…: the files
    # program names its files by the second, the person's folder is the first.
    real = tmp_path / "flatpak-doc" / "Downloads"
    real.mkdir(parents=True)
    link = tmp_path / "user-doc"
    link.symlink_to(tmp_path / "flatpak-doc")
    t = FileTools(Connector(FakeSandro()), [link / "Downloads"])
    assert t._inside_roots(real / "a.pdf")
    assert t._inside_roots(link / "Downloads" / "Images" / "b.jpg")
    assert not t._inside_roots(tmp_path / "elsewhere" / "c.pdf")


def test_files_left_because_they_are_fresh_are_not_hidden(setup):
    sandro, t = setup()
    sandro.plan["moves"] = []
    sandro.plan["recent_files"] = 4
    out = run(t)
    assert "4" in out and "already tidy" not in out


def test_a_folder_the_person_refused_is_released_by_sandro_not_by_gloxi(tmp_path):
    (tmp_path / "Downloads").mkdir()
    sandro = Scripted(tmp_path)
    t = FileTools(Connector(sandro), [], home=tmp_path)
    t.folder_picker = lambda wanted: tmp_path / "Downloads"
    sandro.folder_answer = {"code": "denied_user", "restart_needed": False}
    assert t.ask_folder(tmp_path / "Downloads", "x", name="Downloads").code == "denied_user"
    assert sandro.released == [str(tmp_path / "Downloads")]
    sandro.released.clear()
    t.folder_picker = lambda wanted: tmp_path / "Other"
    assert t.ask_folder(tmp_path / "Downloads", "x", name="Downloads").code == "other_folder"
    assert sandro.released == [str(tmp_path / "Other")]
    sandro.released.clear()
    sandro.folder_answer = {"code": "done", "restart_needed": False}
    t.folder_picker = lambda wanted: tmp_path / "Downloads"
    assert t.ask_folder(tmp_path / "Downloads", "x", name="Downloads").code == "done"
    assert sandro.released == []


def test_a_no_in_the_sandbox_says_that_the_system_access_stays_and_how_to_take_it_back(tmp_path):
    sandro = Scripted(tmp_path)
    sandro.folder_answer = {"code": "denied_user", "restart_needed": False}
    sandro.portal_released = False  # the bundled Sandro cannot take it back
    t = FileTools(Connector(sandro), [], home=tmp_path)
    t.folder_picker = lambda wanted: type(tmp_path)("/run/flatpak/doc/aB3x/Downloads")
    answer = t.ask_folder(tmp_path / "Downloads", "x", name="Downloads")
    assert answer.code == "denied_user" and answer.kept is not None
    said = tidy_flow.TidyFlow._no_access(answer)
    assert "flatpak document-unexport /run/user/" in said and "/doc/aB3x/Downloads" in said
    assert "Nothing was changed" in said
    sandro.portal_released = True  # a host Sandro did
    assert t.ask_folder(tmp_path / "Downloads", "x", name="Downloads").kept is None


def test_the_command_that_takes_back_a_portal_folder_names_it_as_the_host_sees_it():
    from gloxi.tools import unexport_command

    host = "flatpak document-unexport /run/user/1000/doc/aB3x/Downloads"
    assert unexport_command(Path("/run/flatpak/doc/aB3x/Downloads"), 1000) == host
    assert unexport_command(Path("/run/user/1000/doc/aB3x/Downloads"), 1000) == host
    assert unexport_command(Path("/home/me/Downloads"), 1000) is None
