# SPDX-License-Identifier: Apache-2.0
"""Tidying Downloads: plan, move, undo. All files here are invented."""

import os

import pytest

from vilna_mcp_files.files import Files, FilesError
from vilna_mcp_files.server import Server

NOW = 1_800_000_000.0
DAY = 86400


@pytest.fixture
def dl(tmp_path):
    d = tmp_path / "Downloads"
    d.mkdir()
    return d


@pytest.fixture
def files(tmp_path, dl):
    return Files([dl], tmp_path / "backups", clock=lambda: NOW)


def make(dl, name, text="x", age_days=5):
    f = dl / name
    f.write_text(text)
    t = NOW - age_days * DAY
    os.utime(f, (t, t))
    return f


def listing(dl):
    return sorted(str(p.relative_to(dl)) for p in dl.rglob("*") if p.is_file())


def test_plan_sorts_by_kind_and_changes_nothing(files, dl):
    make(dl, "invoice.PDF", "a")
    make(dl, "photo.jpg", "b")
    make(dl, "song.mp3", "c")
    make(dl, "backup.tar.gz", "d")
    make(dl, "mystery.bin", "e")
    before = listing(dl)
    plan = files.tidy_plan(str(dl))
    kinds = {os.path.basename(m["from"]): m["category"] for m in plan["moves"]}
    assert kinds == {
        "invoice.PDF": "Documents",
        "photo.jpg": "Images",
        "song.mp3": "Music",
        "backup.tar.gz": "Archives",
    }
    assert plan["left_in_place"] == 1
    assert plan["deletes"] == 0
    assert listing(dl) == before


def test_duplicates_keep_the_oldest_and_move_the_copy(files, dl):
    make(dl, "report.pdf", "same bytes", age_days=30)
    make(dl, "report (1).pdf", "same bytes", age_days=2)
    make(dl, "other.pdf", "different")
    plan = files.tidy_plan(str(dl))
    assert [os.path.basename(d["keep"]) for d in plan["duplicates"]] == ["report.pdf"]
    dest = {os.path.basename(m["from"]): m["category"] for m in plan["moves"]}
    assert dest["report (1).pdf"] == "Duplicates"
    assert dest["report.pdf"] == "Documents"


def test_old_installers_are_only_listed(files, dl):
    make(dl, "app-1.deb", age_days=200)
    make(dl, "app-2.deb", age_days=3)
    plan = files.tidy_plan(str(dl))
    assert [os.path.basename(o["path"]) for o in plan["old_installers"]] == ["app-1.deb"]
    assert plan["deletes"] == 0


def test_unfinished_recent_hidden_and_linked_files_stay(files, dl):
    make(dl, "movie.mp4.part")
    make(dl, ".hidden.pdf")
    make(dl, "fresh.pdf", age_days=0)
    (dl / "link.pdf").symlink_to(dl / ".hidden.pdf")
    plan = files.tidy_plan(str(dl))
    assert plan["moves"] == []
    assert len(plan["skipped"]) == 4
    assert plan["recent_files"] == 1


def test_move_is_undone_by_restore(files, dl):
    a, b = make(dl, "a.pdf", "A"), make(dl, "b.jpg", "B")
    out = files.move(
        str(dl), [str(a), str(b)], [str(dl / "Documents/a.pdf"), str(dl / "Images/b.jpg")]
    )
    assert listing(dl) == ["Documents/a.pdf", "Images/b.jpg"]
    undone = files.restore(str(dl), out["backup_id"])
    assert listing(dl) == ["a.pdf", "b.jpg"]
    assert not (dl / "Documents").exists()
    assert undone["skipped"] == []
    assert (dl / "a.pdf").read_text() == "A"


def test_undo_leaves_what_the_person_changed_since(files, dl):
    a = make(dl, "a.pdf", "A")
    out = files.move(str(dl), [str(a)], [str(dl / "Documents/a.pdf")])
    (dl / "Documents/a.pdf").unlink()  # the person deleted it afterwards
    (dl / "Documents/mine.pdf").write_text("mine")
    undone = files.restore(str(dl), out["backup_id"])
    assert undone["restored"] == [] and len(undone["skipped"]) == 1
    assert (dl / "Documents/mine.pdf").exists()


def test_move_never_overwrites_and_is_all_or_nothing(files, dl):
    a, b = make(dl, "a.pdf"), make(dl, "b.pdf")
    (dl / "Documents").mkdir()
    (dl / "Documents/b.pdf").write_text("old")
    with pytest.raises(FilesError, match="already exists"):
        files.move(
            str(dl), [str(a), str(b)], [str(dl / "Documents/a.pdf"), str(dl / "Documents/b.pdf")]
        )
    assert (dl / "a.pdf").exists() and not (dl / "Documents/a.pdf").exists()
    assert (dl / "Documents/b.pdf").read_text() == "old"


def test_move_refuses_what_is_outside_the_folder(files, dl, tmp_path):
    a = make(dl, "a.pdf")
    other = tmp_path / "elsewhere.pdf"
    for src, dst in (
        (a, other),
        (a, dl / "x/y/a.pdf"),
        (a, a),
    ):
        with pytest.raises(FilesError):
            files.move(str(dl), [str(src)], [str(dst)])
    with pytest.raises(FilesError):
        files.move(str(dl), [str(other)], [str(dl / "o.pdf")])
    assert listing(dl) == ["a.pdf"]


def test_a_moved_file_keeps_its_content_and_dates(files, dl):
    a = make(dl, "a.pdf", "A", age_days=40)
    mtime = a.stat().st_mtime
    files.move(str(dl), [str(a)], [str(dl / "Documents/a.pdf")])
    moved = dl / "Documents/a.pdf"
    assert moved.read_text() == "A" and moved.stat().st_mtime == mtime


def test_plan_then_move_over_mcp(files, dl):
    make(dl, "a.pdf", "A")
    make(dl, "b.pdf", "B")
    server = Server(files)

    def call(name, **args):
        r = server.handle(
            {
                "jsonrpc": "2.0",
                "id": 1,
                "method": "tools/call",
                "params": {"name": name, "arguments": args},
            }
        )["result"]
        assert not r["isError"], r
        return r["structuredContent"]

    plan = call("tidy_plan", path=str(dl))
    moved = call(
        "move",
        folder=str(dl),
        sources=[m["from"] for m in plan["moves"]],
        destinations=[m["to"] for m in plan["moves"]],
    )
    assert listing(dl) == ["Documents/a.pdf", "Documents/b.pdf"]
    call("restore", path=str(dl), backup_id=moved["backup_id"])
    assert listing(dl) == ["a.pdf", "b.pdf"]
