# SPDX-License-Identifier: Apache-2.0
import io
import json
import time
import zipfile

import pytest

from vilna_mcp_files.files import Files, FilesError
from vilna_mcp_files.server import Server


@pytest.fixture
def files(tmp_path):
    docs = tmp_path / "Documents"
    docs.mkdir()
    return Files([docs], tmp_path / "backups")


def docs(files):
    return files.roots[0]


def test_create_read_write_restore(files):
    p = str(docs(files) / "zvit.txt")
    created = files.create(p, "дата: 1 листопада")
    assert files.read(p)["text"] == "дата: 1 листопада"
    changed = files.write(p, "дата: 2 листопада")
    assert files.read(p)["text"] == "дата: 2 листопада"
    files.restore(p, changed["backup_id"])
    assert files.read(p)["text"] == "дата: 1 листопада"
    files.restore(p, created["backup_id"])  # undo the creation: the file goes away
    assert not (docs(files) / "zvit.txt").exists()


def test_delete_and_restore(files):
    p = docs(files) / "a.txt"
    p.write_text("keep me")
    out = files.delete(str(p))
    assert not p.exists()
    files.restore(str(p), out["backup_id"])
    assert p.read_text() == "keep me"


def test_outside_roots_is_refused(files, tmp_path):
    (tmp_path / "secret").write_text("x")
    with pytest.raises(FilesError):
        files.read(str(tmp_path / "secret"))
    with pytest.raises(FilesError):
        files.read(f"{docs(files)}/../secret")
    (docs(files) / "link").symlink_to(tmp_path / "secret")
    with pytest.raises(FilesError):
        files.read(str(docs(files) / "link"))
    with pytest.raises(FilesError):
        files.read("relative.txt")


def test_create_does_not_overwrite(files):
    p = docs(files) / "a.txt"
    p.write_text("x")
    with pytest.raises(FilesError):
        files.create(str(p), "y")


def test_list_and_search(files):
    d = docs(files)
    (d / "sub").mkdir()
    (d / "sub" / "lyst.txt").write_text("зустріч у вівторок")
    (d / "Zvit.txt").write_text("nothing")
    names = [e["name"] for e in files.list(str(d))["entries"]]
    assert names == ["Zvit.txt", "sub"]
    hits = files.search(str(d), "ВІВТОРОК")["matches"]
    assert hits == [{"path": str(d / "sub" / "lyst.txt"), "match": "text"}]
    assert files.search(str(d), "zvit")["matches"][0]["match"] == "name"


def test_bad_backup_id(files):
    with pytest.raises(FilesError):
        files.restore(str(docs(files) / "a"), "../../etc")
    with pytest.raises(FilesError):
        files.restore(str(docs(files) / "a"), "123")


def test_restore_is_bound_to_its_file_and_undoable(files):
    a, b = docs(files) / "a.txt", docs(files) / "b.txt"
    a.write_text("a1")
    b.write_text("b1")
    out = files.write(str(a), "a2")
    with pytest.raises(FilesError):
        files.restore(str(b), out["backup_id"])
    undo = files.restore(str(a), out["backup_id"])
    assert a.read_text() == "a1"
    files.restore(str(a), undo["backup_id"])
    assert a.read_text() == "a2"


def test_restore_does_not_go_through_a_link_put_in_place_of_the_file(files):
    a, b = docs(files) / "a.txt", docs(files) / "b.txt"
    a.write_text("a1")
    b.write_text("b1")
    out = files.write(str(b), "b2")
    b.unlink()
    b.symlink_to(a)
    with pytest.raises(FilesError):
        files.restore(str(b), out["backup_id"])
    assert a.read_text() == "a1"


def rpc(server, *msgs):
    out = io.StringIO()
    server.serve(io.StringIO("".join(json.dumps(m) + "\n" for m in msgs)), out)
    return [json.loads(x) for x in out.getvalue().splitlines()]


def test_mcp_session(files):
    s = Server(files)
    p = str(docs(files) / "n.txt")
    r = rpc(
        s,
        {
            "jsonrpc": "2.0",
            "id": 1,
            "method": "initialize",
            "params": {"protocolVersion": "2025-06-18"},
        },
        {"jsonrpc": "2.0", "method": "notifications/initialized"},
        {"jsonrpc": "2.0", "id": 2, "method": "tools/list"},
        {
            "jsonrpc": "2.0",
            "id": 3,
            "method": "tools/call",
            "params": {"name": "create", "arguments": {"path": p, "text": "hi"}},
        },
        {
            "jsonrpc": "2.0",
            "id": 4,
            "method": "tools/call",
            "params": {"name": "read", "arguments": {"path": p, "extra": "x"}},
        },
        {
            "jsonrpc": "2.0",
            "id": 5,
            "method": "tools/call",
            "params": {"name": "chmod", "arguments": {}},
        },
    )
    assert [x["id"] for x in r] == [1, 2, 3, 4, 5]
    assert r[0]["result"]["protocolVersion"] == "2025-06-18"
    tools = {t["name"]: t for t in r[1]["result"]["tools"]}
    assert tools["read"]["annotations"]["readOnlyHint"] is True
    assert tools["delete"]["annotations"]["destructiveHint"] is True
    assert r[2]["result"]["isError"] is False
    assert r[2]["result"]["structuredContent"]["backup_id"]
    assert r[3]["result"]["isError"] is True
    assert r[4]["result"]["isError"] is True


def test_backups_expire_after_30_days(tmp_path):
    now = [1_000_000.0]
    d = tmp_path / "Documents"
    d.mkdir()
    files = Files([d], tmp_path / "backups", clock=lambda: now[0])
    a = d / "a.txt"
    a.write_text("v1")
    old = files.write(str(a), "v2")["backup_id"]
    now[0] += 29 * 86400
    files.restore(str(a), old)  # still there after 29 days
    assert a.read_text() == "v1"
    now[0] += 2 * 86400
    assert files.prune() >= 1
    with pytest.raises(FilesError, match="30 days"):
        files.restore(str(a), old)


def test_backups_are_private(files, tmp_path):
    (files.roots[0] / "x.txt").write_text("a")
    files.write(str(files.roots[0] / "x.txt"), "b")
    assert files.backup_dir.stat().st_mode & 0o777 == 0o700
    for folder in files.backup_dir.iterdir():
        assert folder.stat().st_mode & 0o777 == 0o700


# -- restore_snapshot (Mitos snapshots of the home, ADR 0026) -------------


@pytest.fixture
def home(tmp_path):
    """A home with Documents, and snapper-like snapshots 1 (before) and 2 (after)."""
    h = tmp_path / "home"
    (h / "Documents").mkdir(parents=True)
    return h


def snapshot(home, number):
    """Copy the home as it is now into .snapshots/<number>/snapshot."""
    import shutil

    dest = home / ".snapshots" / str(number) / "snapshot"
    shutil.copytree(home, dest, ignore=shutil.ignore_patterns(".snapshots"), symlinks=True)
    return dest


def test_restore_snapshot_undoes_a_change(home, tmp_path):
    f = Files([home / "Documents"], tmp_path / "backups", home=home)
    d = home / "Documents"
    (d / "zvit.odt").write_text("before")
    (d / "gone.txt").write_text("deleted by the action")
    snapshot(home, 1)
    # The action: changes one file, deletes one, creates a file in a new folder.
    (d / "zvit.odt").write_text("after")
    (d / "gone.txt").unlink()
    (d / "new").mkdir()
    (d / "new" / "x.txt").write_text("created")
    snapshot(home, 2)
    paths = [str(d / n) for n in ("zvit.odt", "gone.txt", "new", "new/x.txt")]
    out = f.restore_snapshot(1, paths, post=2)
    assert out["skipped"] == []
    assert (d / "zvit.odt").read_text() == "before"
    assert (d / "gone.txt").read_text() == "deleted by the action"
    assert not (d / "new").exists()
    assert sorted(out["restored"]) == sorted(paths)


def test_restore_snapshot_keeps_later_work(home, tmp_path):
    f = Files([home / "Documents"], tmp_path / "backups", home=home)
    d = home / "Documents"
    (d / "a.txt").write_text("1")
    (d / "b.txt").write_text("1")
    snapshot(home, 1)
    (d / "a.txt").write_text("2")
    (d / "b.txt").write_text("2")
    snapshot(home, 2)
    (d / "b.txt").write_text("3: the person's own edit")
    out = f.restore_snapshot(1, [str(d / "a.txt"), str(d / "b.txt")], post=2)
    assert (d / "a.txt").read_text() == "1"
    assert (d / "b.txt").read_text() == "3: the person's own edit"
    assert out["skipped"] == [{"path": str(d / "b.txt"), "why": "changed again after the action"}]
    # Without post, there is nothing to compare with: it goes back.
    f.restore_snapshot(1, [str(d / "b.txt")])
    assert (d / "b.txt").read_text() == "1"


def test_restore_snapshot_refuses(home, tmp_path):
    outside = tmp_path / "outside"
    outside.mkdir()
    f = Files([home / "Documents", outside], tmp_path / "backups", home=home)
    snapshot(home, 1)
    d = home / "Documents"
    for bad in (
        lambda: f.restore_snapshot(9, [str(d / "a")]),
        lambda: f.restore_snapshot(0, [str(d / "a")]),
        lambda: f.restore_snapshot(True, [str(d / "a")]),
        lambda: f.restore_snapshot(1, []),
        lambda: f.restore_snapshot(1, [str(outside / "a")]),  # not in the home
        lambda: f.restore_snapshot(1, [str(home / "secret")]),  # not in the roots
        lambda: f.restore_snapshot(1, [str(d / "a")], post=7),
    ):
        with pytest.raises(FilesError):
            bad()


def test_snapshot_folders_are_off_limits(home, tmp_path):
    f = Files([home], tmp_path / "backups", home=home)
    snapshot(home, 1)
    with pytest.raises(FilesError):
        f.list(str(home / ".snapshots"))
    with pytest.raises(FilesError):
        f.restore_snapshot(1, [str(home / ".snapshots/1/snapshot/Documents")])


def test_restore_snapshot_over_mcp(home, tmp_path):
    f = Files([home / "Documents"], tmp_path / "backups", home=home)
    (home / "Documents" / "a.txt").write_text("1")
    snapshot(home, 1)
    (home / "Documents" / "a.txt").write_text("2")
    server = Server(f)
    p = str(home / "Documents" / "a.txt")
    ok = server.call("restore_snapshot", {"pre": 1, "paths": [p]})
    assert ok["isError"] is False
    assert ok["structuredContent"]["restored"] == [p]
    for bad in ({"pre": "1", "paths": [p]}, {"pre": 1, "paths": p}, {"pre": 1, "paths": [1]}):
        assert server.call("restore_snapshot", bad)["isError"] is True


def test_restore_is_not_done_through_a_link_named_by_the_caller(tmp_path):
    from vilna_mcp_files.files import Files, FilesError

    root = tmp_path / "root"
    root.mkdir()
    real = root / "a.txt"
    real.write_text("one", encoding="utf-8")
    store = Files([root], tmp_path / "backups")
    backup = store.write(str(real), "two")["backup_id"]
    (root / "alias.txt").symlink_to(real)
    try:
        store.restore(str(root / "alias.txt"), backup)
    except FilesError:
        pass
    else:
        raise AssertionError("restore went through the link")
    assert real.read_text(encoding="utf-8") == "two"


def test_a_read_file_can_be_read_but_nothing_else(tmp_path):
    # Sandro read_files (roadmap 1.2, R-3): a file dropped on Gloxi, outside the folders.
    docs_dir = tmp_path / "Documents"
    docs_dir.mkdir()
    dropped = tmp_path / "Downloads" / "report.txt"
    dropped.parent.mkdir()
    dropped.write_text("звіт")
    (dropped.parent / "other.txt").write_text("не для Gloxi")
    f = Files([docs_dir], tmp_path / "backups", read_files=[dropped])
    assert f.read(str(dropped))["text"] == "звіт"
    with pytest.raises(FilesError):
        f.read(str(dropped.parent / "other.txt"))
    with pytest.raises(FilesError):
        f.write(str(dropped), "змінено")
    with pytest.raises(FilesError):
        f.delete(str(dropped))
    with pytest.raises(FilesError):
        f.list(str(dropped.parent))
    assert dropped.read_text() == "звіт"


def test_a_read_file_swapped_for_a_link_is_refused(tmp_path):
    dropped = tmp_path / "report.txt"
    dropped.write_text("звіт")
    f = Files([], tmp_path / "backups", read_files=[dropped])
    (tmp_path / "secret").write_text("x")
    dropped.unlink()
    dropped.symlink_to(tmp_path / "secret")
    with pytest.raises(FilesError):
        f.read(str(dropped))


def test_search_content_is_a_server_tool_that_ranks_by_what_a_document_says(files):
    (docs(files) / "orenda.txt").write_text(
        "Договір оренди квартири: оренда щомісяця, оренда на рік."
    )
    (docs(files) / "shopping.txt").write_text("молоко, хліб, сир")
    server = Server(files)
    reply = server.call("search_content", {"path": str(docs(files)), "query": "оренда квартири"})
    assert reply["isError"] is False
    found = reply["structuredContent"]["matches"]
    assert found and found[0]["path"].endswith("orenda.txt")
    assert all(not m["path"].endswith("shopping.txt") for m in found)


def test_search_content_stays_inside_the_allowed_folders(files, tmp_path):
    reply = Server(files).call("search_content", {"path": str(tmp_path), "query": "x"})
    assert reply["isError"] is True


def test_read_document_reads_docx_and_refuses_pdf(tmp_path):
    root = tmp_path / "docs"
    root.mkdir()
    xml = (
        '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
        "<w:body><w:p><w:r><w:t>Pay</w:t></w:r><w:r><w:t>ment within 30 days</w:t></w:r></w:p>"
        "<w:p><w:r><w:t>Ends in May</w:t></w:r></w:p></w:body></w:document>"
    )
    with zipfile.ZipFile(root / "deal.docx", "w") as z:
        z.writestr("word/document.xml", xml)
    (root / "deal.pdf").write_bytes(b"%PDF-1.7")
    files = Files([root], tmp_path / "backups")
    text = files.read_document(str(root / "deal.docx"))["text"]
    assert text.splitlines() == ["Payment within 30 days", "Ends in May"]
    with pytest.raises(FilesError):
        files.read_document(str(root / "deal.pdf"))
    with pytest.raises(FilesError):
        files.read_document(str(tmp_path / "outside.docx"))


def test_describe_tells_the_change_from_the_file_itself_and_changes_nothing(files, tmp_path):
    f = docs(files) / "letter.txt"
    files.create(str(f), "Dear Ola,\nwe meet on 12 January.\nBye")
    facts = files.describe(str(f), "Dear Ola,\nwe meet on 14 January.\nBye\nMain St 1")["facts"]
    assert "12 January" in facts["Change 1: was"]
    assert "14 January" in facts["Change 1: will be"]
    assert "Main St 1" in facts["Change 2: added"]
    assert facts["Places changed"] == 2
    assert facts["Words removed"] < facts["Words added"]
    assert "12 January" in f.read_text()


def test_describe_shows_a_change_deep_in_a_long_line(files, tmp_path):
    f = docs(files) / "long.txt"
    files.create(str(f), "word " * 200 + "old end")
    facts = files.describe(str(f), "word " * 200 + "new end")["facts"]
    assert "old end" in facts["Change 1: was"]
    assert "new end" in facts["Change 1: will be"]


def test_describe_of_a_file_it_cannot_compare_says_so(files, tmp_path):
    f = docs(files) / "photo.bin"
    f.parent.mkdir(exist_ok=True)
    f.write_bytes(b"\x89PNG\x00")
    facts = files.describe(str(f), "text")["facts"]
    assert "not plain text" in facts["Please note"]
    assert not any(k.startswith("Change ") for k in facts)


def test_describe_keeps_the_file_from_redrawing_the_window(files, tmp_path):
    f = docs(files) / "a.txt"
    files.create(str(f), "a")
    facts = files.describe(str(f), "b\u202e\x1b[2J")["facts"]
    assert "\u202e" not in facts["Change 1: will be"]
    assert "\x1b" not in facts["Change 1: will be"]


def test_describe_of_moves_warns_of_a_name_that_is_taken(files, tmp_path):
    root = docs(files)
    files.create(str(root / "a.txt"), "a")
    files.create(str(root / "b.txt"), "b")
    facts = files.describe(
        folder=str(root), sources=[str(root / "a.txt")], destinations=[str(root / "b.txt")]
    )["facts"]
    assert "already exists" in facts["Please note"]
    assert facts["Change 1: was"] == "a.txt"


def test_describe_is_bound_to_the_allowed_folders(files, tmp_path):
    secret = tmp_path / "secret.txt"
    secret.write_text("secret")
    with pytest.raises(FilesError):
        files.describe(str(secret))


@pytest.mark.parametrize(
    "old, new",
    [
        ("a b " * 20_000, "b a a " * 13_000),  # one long line
        ("a\nb\n" * 2400, "b\na\na\n" * 1600),  # many lines
    ],
)
def test_describe_of_repeated_words_answers_at_once(files, old, new):
    f = docs(files) / "repeated.txt"
    files.create(str(f), old)
    started = time.monotonic()
    assert files.describe(str(f), new)["facts"]
    assert time.monotonic() - started < 10  # a word by word alignment took minutes


def test_describe_tells_what_an_undo_would_do(files):
    f = docs(files) / "letter.txt"
    created = files.create(str(f), "we meet on 12 January")
    removes = files.describe(str(f), backup_id=created["backup_id"])["facts"]
    assert "removed" in removes["Please note"] and f.exists()

    written = files.write(str(f), "we meet on 14 January")
    back = files.describe(str(f), backup_id=written["backup_id"])["facts"]
    assert back["Change 1: was"].endswith("14 January")
    assert back["Change 1: will be"].endswith("12 January")
    assert "To undo" not in back
    assert f.read_text() == "we meet on 14 January"

    deleted = files.delete(str(f))
    comes = files.describe(str(f), backup_id=deleted["backup_id"])["facts"]
    assert "come back" in comes["Please note"] and not f.exists()


@pytest.mark.parametrize("change", ["write", "delete"])
def test_describe_says_when_there_is_no_file_to_change(files, tmp_path, change):
    missing = docs(files) / "nothing.txt"
    said = files.describe(str(missing), "text" if change == "write" else None, change=change)
    assert set(said) == {"impossible"}


def test_describe_outside_the_folders_does_not_tell_what_is_there(files, tmp_path):
    there = tmp_path / "secret.txt"
    there.write_text("x")
    answers = []
    for path in (there, tmp_path / "nothing.txt"):
        with pytest.raises(FilesError) as e:
            files.describe(str(path), "text", change="write")
        answers.append(str(e.value).replace(str(path), "?"))
    assert answers[0] == answers[1]


def test_a_rewritten_file_keeps_its_last_line_break(files):
    """A model that changes a date gives the text back without it (#952)."""
    path = files.roots[0] / "notes.txt"
    path.write_bytes(b"3 May\r\n")
    files.write(str(path), "7 January")
    assert path.read_bytes() == b"7 January\r\n"


def test_a_save_made_while_the_person_was_asked_is_not_written_over(files):
    path = files.roots[0] / "plan.txt"
    path.write_text("Meet on 3 May\n")
    files.describe(str(path), "Meet on 7 May\n", change="write")
    path.write_text("Meet on 3 May\nBring the papers\n")
    with pytest.raises(FilesError, match="nothing was written"):
        files.write(str(path), "Meet on 7 May\n")
    assert path.read_text() == "Meet on 3 May\nBring the papers\n"
    files.describe(str(path), "Done\n", change="write")
    files.write(str(path), "Done\n")
    assert path.read_text() == "Done\n"
