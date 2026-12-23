# SPDX-License-Identifier: GPL-3.0-or-later
"""Hostile tests for «Tidy up Downloads» (gloxi.tidy_flow and the files it moves), D251.

The flow in gloxi/src/gloxi/tidy_flow.py asks the files program (mcp/files) for a
plan (tidy_plan) and then moves exactly what the plan named (move); the move is
undone with restore from the list of actions. These tests run the flow through a
stand-in for the security layer that passes every call to the real files server,
on real folders under tmp_path, and cover what can go wrong on the way:

- names that collide: a name already taken in the target folder, a folder with the
  file's name, names that differ only in case or Unicode normalisation (also on a
  file system that treats them as one name), identical copies, the same source twice;
- symbolic links: linked files, broken links, link loops, linked category folders,
  a linked Downloads folder, a file swapped for a link between the check and the move;
- a file that disappears between the plan and the move, or during the undo;
- a full disk (ENOSPC), no permission (EACCES, EPERM), another file system (EXDEV),
  a full disk while the undo journal is written;
- cancelling (undo) puts everything back: folders made by the move, files the person
  changed, deleted, recreated or replaced since, a second undo, a half-done undo;
- hostile names and hostile plans: BiDi controls, control characters, a newline,
  "..", a NUL byte, hundreds of files;
- a "no" from the person moves nothing.

All folders and files are invented and live under tmp_path. Known defects of
origin/main are kept as strict xfail at the end, so they fail loudly once fixed.
"""

from __future__ import annotations

import contextlib
import errno
import json
import os
import shutil
import stat
import sys
import unicodedata
from pathlib import Path

import pytest
from test_tidy_flow import Scripted, run
from test_tools import Connector

from gloxi.tools import FileTools

# The files server lives next to gloxi in the repository.
_FILES_SRC = Path(__file__).resolve().parents[2] / "mcp" / "files" / "src"
if _FILES_SRC.is_dir() and str(_FILES_SRC) not in sys.path:
    sys.path.insert(0, str(_FILES_SRC))

pytest.importorskip("sandro")
files_module = pytest.importorskip("vilna_mcp_files.files")
server_module = pytest.importorskip("vilna_mcp_files.server")
Files = files_module.Files
FilesError = files_module.FilesError
Server = server_module.Server

OLD = 1_700_000_000.0  # well before "now": not a download still in progress
NOTHING_MOVED = "Nothing was moved"
DONE = "Done:"


# -- helpers -------------------------------------------------------------------


class Home:
    """An invented home with a Downloads folder, the real files server and the flow."""

    def __init__(self, tmp_path: Path) -> None:
        self.home = tmp_path / "home"
        self.dl = self.home / "Downloads"
        self.dl.mkdir(parents=True)
        self.outside = tmp_path / "outside"
        self.outside.mkdir()
        (self.outside / "secret.txt").write_text("outside-marker", encoding="utf-8")
        self.backups = tmp_path / "backups"
        self.files = Files([self.home], self.backups, home=self.home)
        self.server = Server(self.files)
        self.sandro = StandIn(self)
        self.tools = FileTools(Connector(self.sandro), [self.home], home=self.home)

    def put(self, name: str, text: str | None = None, *, where: Path | None = None) -> Path:
        folder = self.dl if where is None else where
        folder.mkdir(parents=True, exist_ok=True)
        f = folder / name
        f.write_text(name if text is None else text, encoding="utf-8")
        os.utime(f, (OLD, OLD))
        return f

    def plan(self) -> dict:
        return self.files.tidy_plan(str(self.dl))

    def tidy(self) -> dict:
        """Plan and move as the flow does, straight on the files server."""
        plan = self.plan()
        return self.files.move(
            str(self.dl), [m["from"] for m in plan["moves"]], [m["to"] for m in plan["moves"]]
        )

    def flow(self) -> str:
        return run(self.tools)

    def undo(self, backup_id: str) -> dict:
        return self.files.restore(str(self.dl), backup_id)

    def ops(self) -> list[str]:
        return [c["operation"] for c in self.sandro.calls]


class StandIn(Scripted):
    """The security layer as the flow sees it; the calls go to the real files server."""

    def __init__(self, box: Home) -> None:
        super().__init__(box.home)
        self.box = box
        self.deny_move = False
        self.deny_code = "denied_user"
        self.before_move = None  # a callable run after the plan, before the move

    def request_action(self, **kw):
        self.calls.append(kw)
        op = kw["operation"]
        if op == "move" and self.before_move is not None:
            self.before_move()
        if op == "move" and self.deny_move:
            return {"decision": "denied", "code": self.deny_code, "message": "no"}
        answer = self.box.server.call(op, kw["arguments"])
        if answer.get("isError"):
            text = answer["content"][0]["text"]
            return {"decision": "allowed", "code": "tool_error", "message": text}
        return {
            "decision": "allowed",
            "code": "allowed",
            "message": "ok",
            "result": answer["structuredContent"],
            "keros": {"findings": []},
        }


@pytest.fixture
def box(tmp_path: Path) -> Home:
    return Home(tmp_path)


def tree(folder: Path) -> dict[str, tuple]:
    """Every entry under ``folder``: kind, content or link target, inode. Times ignored."""
    out: dict[str, tuple] = {}
    for dirpath, dirnames, filenames in os.walk(folder):
        for name in dirnames + filenames:
            p = Path(dirpath) / name
            rel = str(p.relative_to(folder))
            st = os.lstat(p)
            if stat.S_ISLNK(st.st_mode):
                out[rel] = ("link", os.readlink(p))
            elif stat.S_ISDIR(st.st_mode):
                out[rel] = ("dir",)
            else:
                out[rel] = ("file", p.read_bytes(), st.st_ino)
    return out


def names_in(folder: Path) -> list[str]:
    return sorted(os.listdir(folder)) if folder.is_dir() else []


def outside_untouched(box: Home) -> bool:
    return (
        names_in(box.outside) == ["secret.txt"]
        and (box.outside / "secret.txt").read_text(encoding="utf-8") == "outside-marker"
    )


def move_journals(box: Home) -> list[str]:
    return [
        p.name
        for p in box.backups.iterdir()
        if (p / "meta.json").exists()
        and json.loads((p / "meta.json").read_text()).get("kind") == "moves"
    ]


@pytest.fixture
def fail_link_on(monkeypatch):
    """Make the n-th os.link of a move fail with the given errno."""

    def arm(n: int, err: int) -> None:
        real = os.link
        calls = []

        def link(*a, **k):
            calls.append(1)
            if len(calls) == n:
                raise OSError(err, os.strerror(err))
            return real(*a, **k)

        monkeypatch.setattr(os, "link", link)

    return arm


# -- baseline ------------------------------------------------------------------


def test_the_flow_through_the_real_files_server_sorts_and_says_it_can_be_undone(box):
    box.put("a.pdf")
    box.put("b.jpg")
    out = box.flow()
    assert box.ops() == ["tidy_plan", "move"]
    assert DONE in out and "undo" in out
    assert tree(box.dl).keys() >= {"Documents/a.pdf", "Images/b.jpg"}
    assert "a.pdf" not in tree(box.dl) and "b.jpg" not in tree(box.dl)


def test_a_no_from_the_person_moves_nothing(box):
    box.put("a.pdf")
    box.put("b.jpg")
    before = tree(box.dl)
    box.sandro.deny_move = True
    out = box.flow()
    assert "Nothing was moved, as you said." in out
    assert tree(box.dl) == before


def test_no_answer_in_time_moves_nothing(box):
    box.put("a.pdf")
    before = tree(box.dl)
    box.sandro.deny_move = True
    box.sandro.deny_code = "denied_timeout"
    out = box.flow()
    assert "in time" in out and DONE not in out
    assert tree(box.dl) == before


def test_the_flow_never_asks_for_a_delete(box):
    box.put("a.pdf")
    box.put("copy.pdf", "a.pdf")
    box.flow()
    assert set(box.ops()) <= {"tidy_plan", "move"}


# -- names that collide --------------------------------------------------------


def test_a_name_already_taken_in_the_target_folder_gets_a_new_name(box):
    box.put("report.pdf", "new")
    box.put("report.pdf", "old", where=box.dl / "Documents")
    moved = box.tidy()
    assert (box.dl / "Documents" / "report.pdf").read_text() == "old"
    assert (box.dl / "Documents" / "report (2).pdf").read_text() == "new"
    box.undo(moved["backup_id"])
    assert (box.dl / "report.pdf").read_text() == "new"
    assert (box.dl / "Documents" / "report.pdf").read_text() == "old"
    assert not (box.dl / "Documents" / "report (2).pdf").exists()


def test_a_folder_with_the_files_name_in_the_target_is_not_replaced(box):
    box.put("x.pdf", "file")
    (box.dl / "Documents" / "x.pdf").mkdir(parents=True)
    box.tidy()
    assert (box.dl / "Documents" / "x.pdf").is_dir()
    assert (box.dl / "Documents" / "x (2).pdf").read_text() == "file"


def test_numbered_copies_and_identical_files_never_land_on_each_other(box):
    for n in ("a.pdf", "a (1).pdf", "a (2).pdf"):
        box.put(n, "same")
    box.put("a (1).pdf", "older", where=box.dl / "Duplicates")
    before = tree(box.dl)
    moved = box.tidy()
    after = tree(box.dl)
    files_after = [k for k, v in after.items() if v[0] == "file"]
    assert len(files_after) == 4
    assert (box.dl / "Duplicates" / "a (1).pdf").read_text() == "older"
    box.undo(moved["backup_id"])
    now = tree(box.dl)
    for name in ("a.pdf", "a (1).pdf", "a (2).pdf"):
        assert now[name] == before[name]
    assert now["Duplicates/a (1).pdf"] == before["Duplicates/a (1).pdf"]


def test_names_that_differ_only_in_case_are_both_kept_on_a_case_sensitive_disk(box):
    box.put("a.pdf", "lower")
    box.put("A.PDF", "upper")
    moved = box.tidy()
    docs = box.dl / "Documents"
    assert (docs / "a.pdf").read_text() == "lower"
    assert (docs / "A.PDF").read_text() == "upper"
    box.undo(moved["backup_id"])
    assert (box.dl / "a.pdf").read_text() == "lower"
    assert (box.dl / "A.PDF").read_text() == "upper"


@pytest.mark.parametrize("kind", ["case", "normalisation"])
def test_on_a_disk_that_folds_case_or_normalisation_nothing_is_overwritten(box, monkeypatch, kind):
    """Simulate a case-insensitive or normalisation-insensitive folder: a link whose
    name equals an existing one when folded fails with EEXIST, as such disks do."""
    if kind == "case":
        existing, coming = "Report.pdf", "report.pdf"
        fold = str.casefold
    else:
        existing = unicodedata.normalize("NFD", "caf\u00e9.pdf")
        coming = unicodedata.normalize("NFC", "caf\u00e9.pdf")

        def fold(s: str) -> str:
            return unicodedata.normalize("NFC", s)

    box.put(existing, "OLD", where=box.dl / "Documents")
    box.put(coming, "NEW")
    plan = box.plan()
    real = os.link

    def link(src, dst, **kw):
        there = os.listdir(kw["dst_dir_fd"])
        if dst not in there and any(fold(n) == fold(dst) for n in there):
            raise FileExistsError(errno.EEXIST, "File exists")
        return real(src, dst, **kw)

    monkeypatch.setattr(os, "link", link)
    with pytest.raises(FilesError, match="no file was moved"):
        box.files.move(
            str(box.dl), [m["from"] for m in plan["moves"]], [m["to"] for m in plan["moves"]]
        )
    assert (box.dl / "Documents" / existing).read_text() == "OLD"
    assert (box.dl / coming).read_text() == "NEW"


def test_two_files_sent_to_the_same_place_move_nothing(box):
    box.put("a.pdf")
    box.put("b.pdf")
    before = tree(box.dl)
    with pytest.raises(FilesError, match="both go to"):
        box.files.move(
            str(box.dl),
            [str(box.dl / "a.pdf"), str(box.dl / "b.pdf")],
            [str(box.dl / "Documents" / "x.pdf"), str(box.dl / "Documents" / "x.pdf")],
        )
    assert tree(box.dl) == before


def test_the_same_source_twice_moves_nothing_and_keeps_the_file(box):
    box.put("a.pdf", "A")
    before = tree(box.dl)
    with pytest.raises(FilesError):
        box.files.move(
            str(box.dl),
            [str(box.dl / "a.pdf"), str(box.dl / "a.pdf")],
            [str(box.dl / "Documents" / "a.pdf"), str(box.dl / "Images" / "a.pdf")],
        )
    assert tree(box.dl) == before


def test_a_target_that_appears_between_the_check_and_the_move_is_not_overwritten(box, monkeypatch):
    box.put("a.pdf", "mine")
    real = os.link

    def link(src, dst, **kw):
        fd = os.open(dst, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o644, dir_fd=kw["dst_dir_fd"])
        os.write(fd, b"person")
        os.close(fd)
        return real(src, dst, **kw)

    monkeypatch.setattr(os, "link", link)
    out = box.flow()
    assert NOTHING_MOVED in out and DONE not in out
    assert (box.dl / "Documents" / "a.pdf").read_text() == "person"
    assert (box.dl / "a.pdf").read_text() == "mine"


def test_a_category_folder_that_is_a_file_stops_the_plan_and_moves_nothing(box):
    box.put("a.pdf")
    (box.dl / "Documents").write_text("not a folder")
    before = tree(box.dl)
    out = box.flow()
    assert NOTHING_MOVED in out and DONE not in out
    assert box.ops() == ["tidy_plan"]
    assert tree(box.dl) == before


def test_a_category_folder_that_becomes_a_file_after_the_plan_moves_nothing(box):
    box.put("a.pdf")
    plan = box.plan()
    (box.dl / "Documents").write_text("not a folder")
    before = tree(box.dl)
    with pytest.raises(FilesError, match="not a folder"):
        box.files.move(
            str(box.dl), [m["from"] for m in plan["moves"]], [m["to"] for m in plan["moves"]]
        )
    assert tree(box.dl) == before


# -- symbolic links ------------------------------------------------------------


def test_linked_files_broken_links_and_link_loops_are_not_planned(box):
    box.put("a.pdf")
    os.symlink(box.outside / "secret.txt", box.dl / "linked.pdf")
    os.symlink(box.outside / "missing.pdf", box.dl / "broken.pdf")
    os.symlink("loop.pdf", box.dl / "loop.pdf")
    os.symlink(box.dl / "a.pdf", box.dl / "inside.pdf")
    plan = box.plan()
    assert [Path(m["from"]).name for m in plan["moves"]] == ["a.pdf"]
    skipped = {s["name"] for s in plan["skipped"]}
    assert {"linked.pdf", "broken.pdf", "loop.pdf", "inside.pdf"} <= skipped


def test_moving_a_link_directly_is_refused(box):
    os.symlink(box.outside / "secret.txt", box.dl / "linked.pdf")
    os.symlink(box.outside / "missing.pdf", box.dl / "broken.pdf")
    before = tree(box.dl)
    for name in ("linked.pdf", "broken.pdf"):
        with pytest.raises(FilesError):
            box.files.move(str(box.dl), [str(box.dl / name)], [str(box.dl / "Documents" / name)])
    assert tree(box.dl) == before
    assert outside_untouched(box)


@pytest.mark.parametrize("target", ["outside", "loop", "broken", "inside"])
def test_a_linked_category_folder_is_refused_and_nothing_moves(box, target):
    box.put("a.pdf")
    (box.dl / "Real").mkdir()
    dest = {
        "outside": box.outside,
        "loop": Path("Documents"),
        "broken": box.home / "missing",
        "inside": box.dl / "Real",
    }[target]
    os.symlink(dest, box.dl / "Documents")
    before = tree(box.dl)
    out = box.flow()
    assert DONE not in out
    assert tree(box.dl) == before
    with pytest.raises(FilesError):
        box.files.move(str(box.dl), [str(box.dl / "a.pdf")], [str(box.dl / "Documents" / "a.pdf")])
    assert tree(box.dl) == before
    assert outside_untouched(box)
    assert names_in(box.dl / "Real") == []


def test_a_downloads_folder_that_is_a_link_to_outside_is_refused(box):
    other = box.outside / "Downloads"
    other.mkdir()
    (other / "a.pdf").write_text("A")
    os.utime(other / "a.pdf", (OLD, OLD))
    box.dl.rmdir()
    os.symlink(other, box.dl)
    out = box.flow()
    assert DONE not in out
    assert names_in(other) == ["a.pdf"]


def test_a_category_folder_swapped_for_a_link_to_outside_during_the_move(box, monkeypatch):
    box.put("a.pdf")
    (box.dl / "Documents").mkdir()
    real = Files._move_one

    def swap(self, src, dst):
        (box.dl / "Documents").rmdir()
        os.symlink(box.outside, box.dl / "Documents")
        return real(self, src, dst)

    monkeypatch.setattr(Files, "_move_one", swap)
    out = box.flow()
    assert DONE not in out
    assert (box.dl / "a.pdf").exists()
    assert outside_untouched(box)


def test_undo_refuses_when_the_moved_file_was_replaced_by_a_link_outside(box):
    box.put("a.pdf")
    moved = box.tidy()
    (box.dl / "Documents" / "a.pdf").unlink()
    os.symlink(box.outside / "secret.txt", box.dl / "Documents" / "a.pdf")
    with pytest.raises(FilesError):
        box.undo(moved["backup_id"])
    assert outside_untouched(box)
    assert not (box.dl / "a.pdf").exists()


def test_undo_refuses_when_the_category_folder_was_replaced_by_a_link_outside(box):
    box.put("a.pdf")
    moved = box.tidy()
    other = box.outside / "Documents"
    other.mkdir()
    (other / "a.pdf").write_text("OUTSIDE")
    shutil.rmtree(box.dl / "Documents")
    os.symlink(other, box.dl / "Documents")
    with pytest.raises(FilesError):
        box.undo(moved["backup_id"])
    assert (other / "a.pdf").read_text() == "OUTSIDE"
    assert not (box.dl / "a.pdf").exists()


# -- a file disappears during the action ---------------------------------------


def test_a_file_gone_between_the_plan_and_the_move_moves_nothing(box):
    box.put("a.pdf")
    box.put("b.jpg")
    box.sandro.before_move = lambda: (box.dl / "a.pdf").unlink()
    out = box.flow()
    assert NOTHING_MOVED in out and DONE not in out
    assert names_in(box.dl) == ["b.jpg"]


def test_a_file_gone_in_the_middle_takes_the_earlier_moves_back(box, monkeypatch):
    for n in ("a.pdf", "b.jpg", "c.png"):
        box.put(n)
    real = Files._move_one
    calls = []

    def vanish(self, src, dst):
        calls.append(src.name)
        if len(calls) == 2:
            src.unlink()
        return real(self, src, dst)

    monkeypatch.setattr(Files, "_move_one", vanish)
    out = box.flow()
    assert NOTHING_MOVED in out and DONE not in out
    assert names_in(box.dl) == ["a.pdf", "c.png"]
    assert tree(box.dl)["a.pdf"][1] == b"a.pdf"


def test_the_downloads_folder_gone_before_the_flow_is_said_in_words(box):
    shutil.rmtree(box.dl)
    out = box.flow()
    assert "could not find" in out
    assert box.ops() == []


def test_a_file_gone_before_the_undo_is_skipped_and_the_others_come_back(box):
    for n in ("a.pdf", "b.jpg", "c.png"):
        box.put(n)
    moved = box.tidy()
    (box.dl / "Images" / "b.jpg").unlink()
    undone = box.undo(moved["backup_id"])
    assert sorted(Path(p).name for p in undone["restored"]) == ["a.pdf", "c.png"]
    assert len(undone["skipped"]) == 1
    assert "b.jpg" in undone["skipped"][0]["path"]
    assert names_in(box.dl) == ["a.pdf", "c.png"]


def test_the_category_folder_gone_before_the_undo_loses_nothing_else(box):
    box.put("a.pdf")
    box.put("b.jpg")
    moved = box.tidy()
    shutil.rmtree(box.dl / "Images")
    undone = box.undo(moved["backup_id"])
    assert [Path(p).name for p in undone["restored"]] == ["a.pdf"]
    assert len(undone["skipped"]) == 1
    assert (box.dl / "a.pdf").read_text() == "a.pdf"


# -- disk full, no permission, another file system -----------------------------


@pytest.mark.parametrize("err", [errno.ENOSPC, errno.EXDEV, errno.EACCES, errno.EDQUOT])
def test_a_failure_in_the_middle_takes_every_earlier_move_back(box, fail_link_on, err):
    for n in ("a.pdf", "b.jpg", "c.png"):
        box.put(n)
    before = tree(box.dl)
    fail_link_on(2, err)
    out = box.flow()
    assert NOTHING_MOVED in out and DONE not in out
    assert tree(box.dl) == before  # also the folders the move made are gone


def test_a_full_disk_on_the_first_file_leaves_no_empty_folder(box, fail_link_on):
    box.put("a.pdf")
    before = tree(box.dl)
    fail_link_on(1, errno.ENOSPC)
    out = box.flow()
    assert NOTHING_MOVED in out
    assert tree(box.dl) == before


def test_no_permission_to_make_the_category_folder_moves_nothing(box, monkeypatch):
    box.put("a.pdf")
    before = tree(box.dl)
    real = os.mkdir

    def mkdir(path, *a, **k):
        if path == "Documents":
            raise PermissionError(errno.EACCES, "Permission denied")
        return real(path, *a, **k)

    monkeypatch.setattr(os, "mkdir", mkdir)
    out = box.flow()
    assert NOTHING_MOVED in out and DONE not in out
    assert tree(box.dl) == before


def test_a_read_only_downloads_folder_moves_nothing(box):
    if os.geteuid() == 0:
        pytest.skip("root is not stopped by folder permissions")
    box.put("a.pdf")
    before = tree(box.dl)
    os.chmod(box.dl, 0o500)
    try:
        out = box.flow()
    finally:
        os.chmod(box.dl, 0o700)
    assert NOTHING_MOVED in out and DONE not in out
    assert tree(box.dl) == before


def test_a_move_that_cannot_be_taken_back_is_not_called_done(box, monkeypatch):
    box.put("a.pdf")
    box.put("b.jpg")
    real = Files._move_one
    calls = []

    def flaky(self, src, dst):
        calls.append(1)
        if len(calls) >= 2:
            raise FilesError("boom")
        return real(self, src, dst)

    monkeypatch.setattr(Files, "_move_one", flaky)
    out = box.flow()
    assert DONE not in out and NOTHING_MOVED in out


# -- cancelling puts everything back -------------------------------------------


def test_undo_puts_every_file_back_and_removes_the_folders_the_move_made(box):
    for n in ("a.pdf", "b.jpg", "c.png", "d.mp3", "e.zip"):
        box.put(n)
    before = tree(box.dl)
    out = box.flow()
    assert DONE in out
    moves = move_journals(box)
    assert len(moves) == 1
    undone = box.undo(moves[0])
    assert undone["skipped"] == []
    assert tree(box.dl) == before


def test_undo_keeps_a_folder_that_was_there_before(box):
    (box.dl / "Documents").mkdir()
    box.put("a.pdf")
    moved = box.tidy()
    box.undo(moved["backup_id"])
    assert (box.dl / "Documents").is_dir()
    assert names_in(box.dl / "Documents") == []


def test_undo_keeps_a_file_the_person_put_into_the_new_folder(box):
    box.put("a.pdf")
    moved = box.tidy()
    (box.dl / "Documents" / "mine.txt").write_text("mine")
    box.undo(moved["backup_id"])
    assert (box.dl / "Documents" / "mine.txt").read_text() == "mine"
    assert (box.dl / "a.pdf").exists()


def test_undo_does_not_overwrite_a_file_downloaded_again_under_the_old_name(box):
    box.put("a.pdf", "first")
    moved = box.tidy()
    (box.dl / "a.pdf").write_text("second")
    undone = box.undo(moved["backup_id"])
    assert undone["restored"] == [] and len(undone["skipped"]) == 1
    assert (box.dl / "a.pdf").read_text() == "second"
    assert (box.dl / "Documents" / "a.pdf").read_text() == "first"


def test_undo_brings_back_the_persons_later_edit_instead_of_losing_it(box):
    box.put("a.pdf", "first")
    moved = box.tidy()
    (box.dl / "Documents" / "a.pdf").write_text("edited later")
    box.undo(moved["backup_id"])
    assert (box.dl / "a.pdf").read_text() == "edited later"


def test_a_second_undo_changes_nothing(box):
    box.put("a.pdf")
    box.put("b.jpg")
    moved = box.tidy()
    box.undo(moved["backup_id"])
    before = tree(box.dl)
    again = box.undo(moved["backup_id"])
    assert again["restored"] == [] and len(again["skipped"]) == 2
    assert tree(box.dl) == before


def test_a_half_done_undo_can_be_finished_by_undoing_again(box, monkeypatch):
    for n in ("a.pdf", "b.jpg", "c.png"):
        box.put(n)
    before = tree(box.dl)
    moved = box.tidy()
    real = os.link
    calls = []

    def link(*a, **k):
        calls.append(1)
        if len(calls) == 2:
            raise OSError(errno.ENOSPC, "No space left on device")
        return real(*a, **k)

    monkeypatch.setattr(os, "link", link)
    first = box.undo(moved["backup_id"])
    assert len(first["skipped"]) == 1
    monkeypatch.setattr(os, "link", real)
    box.undo(moved["backup_id"])
    assert tree(box.dl) == before


def test_undo_of_a_tidy_up_with_renamed_collisions_restores_the_original_names(box):
    box.put("report.pdf", "new")
    box.put("report.pdf", "old", where=box.dl / "Documents")
    before = tree(box.dl)
    moved = box.tidy()
    box.undo(moved["backup_id"])
    assert tree(box.dl) == before


def test_undo_with_a_damaged_journal_moves_nothing(box):
    box.put("a.pdf")
    moved = box.tidy()
    meta_path = box.backups / moved["backup_id"] / "meta.json"
    meta = json.loads(meta_path.read_text())
    meta["made"] = [".."]
    meta_path.write_text(json.dumps(meta))
    after_move = tree(box.dl)
    with pytest.raises(FilesError, match="damaged"):
        box.undo(moved["backup_id"])
    assert tree(box.dl) == after_move
    assert box.home.is_dir()


def test_undo_with_the_journal_gone_says_so_and_changes_nothing(box):
    box.put("a.pdf")
    moved = box.tidy()
    shutil.rmtree(box.backups / moved["backup_id"])
    after_move = tree(box.dl)
    with pytest.raises(FilesError, match="no backup"):
        box.undo(moved["backup_id"])
    assert tree(box.dl) == after_move


# -- hostile names and hostile plans -------------------------------------------


HOSTILE_NAMES = [
    "invoice\\u202efdp.pdf",
    "report\\u2066.pdf",
    "two\\nlines.pdf",
    "tab\\there.pdf",
    "-rf.pdf",
    "del\\x7f.pdf",
    "zero\\u200bwidth.pdf",
    "line\\u2028sep.pdf",
    "\\u0437\\u0432\\u0456\\u0442.pdf",
]


def hostile(i: int) -> str:
    return HOSTILE_NAMES[i].encode("ascii").decode("unicode_escape")


@pytest.mark.parametrize("i", range(len(HOSTILE_NAMES)))
def test_hostile_names_stay_inside_downloads_and_come_back_with_undo(box, i):
    name = hostile(i)
    box.put(name, "content")
    before = tree(box.dl)
    moved = box.tidy()
    assert moved["moved"] == 1
    target = Path(moved["moves"][0]["to"])
    assert target.parent.parent == box.dl and target.name == name
    box.undo(moved["backup_id"])
    assert tree(box.dl) == before
    assert outside_untouched(box)


def test_dot_names_are_left_alone(box):
    box.put("..pdf")
    box.put("...pdf")
    plan = box.plan()
    assert plan["moves"] == []
    assert {s["name"] for s in plan["skipped"]} == {"..pdf", "...pdf"}


def test_a_plan_path_with_dotdot_never_moves_a_file_out_of_downloads(box):
    box.put("a.pdf")
    plan = box.plan()
    before = tree(box.home)
    for dst in (
        box.dl / ".." / "a.pdf",
        box.dl / "Documents" / ".." / ".." / "a.pdf",
        box.dl / ".." / ".." / "outside" / "a.pdf",
    ):
        with pytest.raises(FilesError):
            box.files.move(str(box.dl), [plan["moves"][0]["from"]], [str(dst)])
    assert tree(box.home) == before
    assert outside_untouched(box)


def test_a_nul_byte_in_a_move_is_refused(box):
    box.put("a.pdf")
    before = tree(box.dl)
    with pytest.raises(FilesError):
        box.files.move(str(box.dl), [str(box.dl / "a.pdf")], [str(box.dl / "Doc\x00uments/a.pdf")])
    assert tree(box.dl) == before


def test_more_files_than_fit_are_moved_in_parts_and_each_part_can_be_undone(box):
    for i in range(450):
        box.put(f"f{i:03}.pdf", str(i))
    before = tree(box.dl)
    plan = box.plan()
    assert plan["truncated"] is True and len(plan["moves"]) == 400
    assert plan["moves_total"] == 450
    out = box.flow()
    assert DONE in out and "ask me again" in out
    assert sum(1 for k in tree(box.dl) if k.startswith("Documents/")) == 400
    second = box.tidy()
    assert second["moved"] == 50
    box.undo(second["backup_id"])
    first = [b for b in move_journals(box) if b != second["backup_id"]]
    assert len(first) == 1
    box.undo(first[0])
    assert tree(box.dl) == before


def test_more_than_the_limit_in_one_move_is_refused(box):
    box.put("a.pdf")
    before = tree(box.dl)
    srcs = [str(box.dl / "a.pdf")] * 401
    with pytest.raises(FilesError, match="at most"):
        box.files.move(str(box.dl), srcs, [str(box.dl / f"Documents/{i}.pdf") for i in range(401)])
    assert tree(box.dl) == before


def scripted_plan(box: Home, moves) -> Scripted:
    sandro = Scripted(box.home)
    sandro.plan["moves"] = moves
    box.tools = FileTools(Connector(sandro), [box.home], home=box.home)
    return sandro


def test_a_plan_that_names_a_file_outside_downloads_is_not_sent_on(box):
    sandro = scripted_plan(
        box, [{"from": "/etc/hostname", "to": str(box.dl / "Documents/h"), "category": "Documents"}]
    )
    out = box.flow()
    assert [c["operation"] for c in sandro.calls] == ["tidy_plan"]
    assert DONE not in out


@pytest.mark.parametrize("bad", [None, [], "x", {"moves": "x"}, {"moves": None}, {"moves": {}}])
def test_a_plan_answer_of_the_wrong_shape_moves_nothing(box, bad):
    sandro = Scripted(box.home)
    sandro.plan = bad
    box.tools = FileTools(Connector(sandro), [box.home], home=box.home)
    out = box.flow()
    assert [c["operation"] for c in sandro.calls] == ["tidy_plan"]
    assert NOTHING_MOVED in out


def test_malformed_entries_in_the_plan_are_dropped(box):
    d = box.dl
    sandro = scripted_plan(
        box,
        [
            {"from": str(d / "a.pdf"), "to": str(d / "Documents/a.pdf"), "category": "Documents"},
            "junk",
            {"from": 1},
            {"to": str(d / "x")},
            None,
        ],
    )
    box.flow()
    move = [c for c in sandro.calls if c["operation"] == "move"]
    assert len(move) == 1
    assert move[0]["arguments"]["sources"] == [str(d / "a.pdf")]


# -- known defects of origin/main (strict xfail) -------------------------------

XFAIL = pytest.mark.xfail(strict=True)


@XFAIL(
    reason="move: if the undo journal cannot be written, the files stay moved and no id is given"
)
def test_a_full_disk_while_writing_the_undo_journal_does_not_leave_files_moved(box, monkeypatch):
    box.put("a.pdf")
    box.put("b.jpg")
    before = tree(box.dl)

    def boom(*a, **k):
        raise OSError(errno.ENOSPC, "No space left on device")

    monkeypatch.setattr(box.files, "_journal_moves", boom)
    out = box.flow()
    # Either the move is taken back, or it is reported as done with a way to undo it.
    assert tree(box.dl) == before or DONE in out


@XFAIL(reason="move: 'Nothing was moved' is said although the files were moved without a journal")
def test_the_flow_does_not_say_nothing_was_moved_when_the_files_were_moved(box, monkeypatch):
    box.put("a.pdf")
    before = tree(box.dl)

    def boom(*a, **k):
        raise OSError(errno.ENOSPC, "No space left on device")

    monkeypatch.setattr(box.files, "_journal_moves", boom)
    out = box.flow()
    assert not (tree(box.dl) != before and NOTHING_MOVED in out)


@XFAIL(
    reason="move: when the source cannot be unlinked after the link, the copy stays at the target"
)
def test_a_source_that_cannot_be_removed_leaves_no_copy_at_the_target(box, monkeypatch):
    for n in ("a.pdf", "b.jpg", "c.png"):
        box.put(n)
    before = tree(box.dl)
    real = os.unlink

    source_dir = os.stat(box.dl)

    def unlink(name, *a, **k):
        where = os.fstat(k["dir_fd"]) if "dir_fd" in k else None
        same = where is not None and (where.st_dev, where.st_ino) == (
            source_dir.st_dev,
            source_dir.st_ino,
        )
        if name == "b.jpg" and same:  # only the copy in Downloads cannot be removed
            raise PermissionError(errno.EPERM, "Operation not permitted")
        return real(name, *a, **k)

    monkeypatch.setattr(os, "unlink", unlink)
    out = box.flow()
    monkeypatch.setattr(os, "unlink", real)
    assert NOTHING_MOVED in out
    assert tree(box.dl) == before


@XFAIL(reason="move: a file swapped for a link to outside between the check and the link is moved")
def test_a_file_swapped_for_a_link_to_outside_is_not_moved(box, monkeypatch):
    box.put("a.pdf")
    real = os.link

    def link(src, dst, **kw):
        os.unlink(src, dir_fd=kw["src_dir_fd"])
        os.symlink(box.outside / "secret.txt", src, dir_fd=kw["src_dir_fd"])
        return real(src, dst, **kw)

    monkeypatch.setattr(os, "link", link)
    box.flow()
    monkeypatch.setattr(os, "link", real)
    target = box.dl / "Documents" / "a.pdf"
    assert not target.is_symlink()
    assert outside_untouched(box)


@XFAIL(
    reason="undo: a moved file replaced by a link to another file makes undo move that other file"
)
def test_undo_does_not_move_the_file_a_replaced_link_points_to(box):
    box.put("a.pdf", "A")
    box.put("other.pdf", "OTHER")
    moved = box.files.move(
        str(box.dl), [str(box.dl / "a.pdf")], [str(box.dl / "Documents" / "a.pdf")]
    )
    target = box.dl / "Documents" / "a.pdf"
    target.unlink()
    os.symlink(box.dl / "other.pdf", target)
    with contextlib.suppress(FilesError):
        box.undo(moved["backup_id"])
    assert (box.dl / "other.pdf").read_text() == "OTHER"
    assert not (box.dl / "a.pdf").exists()


@XFAIL(
    reason="undo: a category folder replaced by a link lets undo move a file from another folder"
)
def test_undo_does_not_follow_a_category_folder_replaced_by_a_link(box):
    box.put("a.pdf", "A")
    moved = box.files.move(
        str(box.dl), [str(box.dl / "a.pdf")], [str(box.dl / "Documents" / "a.pdf")]
    )
    other = box.home / "Other"
    other.mkdir()
    (other / "a.pdf").write_text("OTHER FOLDER")
    shutil.rmtree(box.dl / "Documents")
    os.symlink(other, box.dl / "Documents")
    with contextlib.suppress(FilesError):
        box.undo(moved["backup_id"])
    assert (other / "a.pdf").read_text() == "OTHER FOLDER"
    assert not (box.dl / "a.pdf").exists()


@XFAIL(reason="tidy_flow: a NUL byte in a path of the plan crashes the flow with ValueError")
def test_a_nul_byte_in_the_plan_does_not_crash_the_flow(box):
    d = box.dl
    sandro = scripted_plan(
        box,
        [
            {
                "from": str(d / "a\x00.pdf"),
                "to": str(d / "Documents/a.pdf"),
                "category": "Documents",
            }
        ],
    )
    out = box.flow()
    assert DONE not in out
    assert [c["operation"] for c in sandro.calls] == ["tidy_plan"]


@XFAIL(reason="tidy_flow: a plan path with '..' passes the allowed-folder check on the spelling")
def test_a_plan_path_with_dotdot_is_not_sent_on_by_the_flow(box):
    d = box.dl
    sandro = scripted_plan(
        box,
        [
            {
                "from": str(d / "a.pdf"),
                "to": str(d / ".." / ".." / "outside" / "a.pdf"),
                "category": "Documents",
            }
        ],
    )
    box.flow()
    assert [c["operation"] for c in sandro.calls] == ["tidy_plan"]
