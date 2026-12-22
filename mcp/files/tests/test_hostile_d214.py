# SPDX-License-Identifier: Apache-2.0
"""Hostile security tests for mcp/files (D214): TOCTOU, symlinks, bidi/NUL, and confinement.

Complements test_hostile_paths.py and test_hostile_content_search.py without duplicating
their cases. Focuses on:

* mid-call TOCTOU (replacing a file or directory with a symlink between resolve() and the
  underlying OS operation, both deterministically via monkeypatch hooks and under a real
  concurrent thread race);
* directory-symlink traversal in _own() and move() / write() / delete() / restore_snapshot();
* backup-journal and snapshot-restore confinement (including forged made entries with "..",
  _open_dir() re-validation against .snapshots and backup_dir, and search() leaking an
  in-root backup_dir);
* path traversal, symlink escapes, and read_files confinement for the tools not covered in
  test_hostile_paths.py (move, tidy_plan, search_content);
* hostile filenames across all tools: NUL bytes, lone surrogates, Unicode bidi overrides and
  isolates, zero-width and control characters, Windows device names, and overlong names.

Strict security assertions are intentional: failing tests expose real bypasses in mcp/files
and must not be weakened to match current defects.
"""

from __future__ import annotations

import json
import os
import shutil
import threading
import time
from dataclasses import dataclass
from pathlib import Path

import pytest
from vilna_mcp_files import content_search as content_search_module
from vilna_mcp_files.files import Files, FilesError
from vilna_mcp_files.server import Server

SECRET = "HOSTILE-D214-OUTSIDE-SECRET"
BACKUP_SECRET = "HOSTILE-D214-BACKUP-SECRET"


# -- helpers -----------------------------------------------------------------


@dataclass
class Sandbox:
    tmp: Path
    home: Path
    root: Path
    outside: Path
    sibling: Path
    backups: Path
    files: Files
    server: Server

    @property
    def secret(self) -> Path:
        return self.outside / "secret.txt"

    def call(self, tool: str, **args) -> dict:
        return self.server.call(tool, args)


@pytest.fixture
def box(tmp_path: Path) -> Sandbox:
    home = tmp_path / "home"
    root = home / "Documents"
    root.mkdir(parents=True)
    (root / "sub").mkdir()
    (root / "sub" / "note.txt").write_text("allowed note", encoding="utf-8")

    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "secret.txt").write_text(SECRET, encoding="utf-8")

    sibling = home / "Documents-evil"
    sibling.mkdir()
    (sibling / "secret.txt").write_text(SECRET, encoding="utf-8")

    shutil.copytree(home, home / ".snapshots" / "1" / "snapshot", symlinks=True)

    backups = tmp_path / "backups"
    files = Files([root], backups, home=home)
    return Sandbox(tmp_path, home, root, outside, sibling, backups, files, Server(files))


def swap_dir_to_symlink(target_dir: Path, link_dest: Path) -> None:
    """Replace an existing directory with a symlink pointing to link_dest."""
    shutil.rmtree(target_dir)
    os.symlink(link_dest, target_dir)


def swap_file_to_symlink(target_file: Path, link_dest: Path) -> None:
    """Replace an existing regular file with a symlink pointing to link_dest."""
    target_file.unlink()
    os.symlink(link_dest, target_file)


def text_of(result: dict) -> str:
    return result["content"][0]["text"]


# -- 1. Mid-call TOCTOU (deterministic swap between resolve and action) ------


def test_toctou_list_swapped_folder_must_not_leak_outside(
    box: Sandbox, monkeypatch: pytest.MonkeyPatch
) -> None:
    victim = box.root / "swap_list"
    victim.mkdir()
    (victim / "ok.txt").write_text("ok", encoding="utf-8")

    orig_resolve = box.files.resolve

    def resolve_then_swap(path: str, *, read_file: bool = False) -> Path:
        resolved = orig_resolve(path, read_file=read_file)
        if resolved == victim:
            swap_dir_to_symlink(victim, box.outside)
        return resolved

    monkeypatch.setattr(box.files, "resolve", resolve_then_swap)

    with pytest.raises(FilesError):
        result = box.files.list(str(victim))
        names = [e["name"] for e in result["entries"]]
        assert "secret.txt" not in names


def test_toctou_search_swapped_folder_must_not_leak_outside(
    box: Sandbox, monkeypatch: pytest.MonkeyPatch
) -> None:
    victim = box.root / "swap_search"
    victim.mkdir()
    (victim / "ok.txt").write_text("ok", encoding="utf-8")

    orig_resolve = box.files.resolve

    def resolve_then_swap(path: str, *, read_file: bool = False) -> Path:
        resolved = orig_resolve(path, read_file=read_file)
        if resolved == victim:
            swap_dir_to_symlink(victim, box.outside)
        return resolved

    monkeypatch.setattr(box.files, "resolve", resolve_then_swap)

    with pytest.raises(FilesError):
        result = box.files.search(str(victim), "secret")
        assert result["matches"] == []


def test_toctou_restore_swapped_parent_must_not_overwrite_outside(
    box: Sandbox, monkeypatch: pytest.MonkeyPatch
) -> None:
    victim_dir = box.root / "swap_restore"
    victim_dir.mkdir()
    victim_file = victim_dir / "secret.txt"
    victim_file.write_text("v1-safe", encoding="utf-8")
    backup_id = box.files.write(str(victim_file), "v2-safe")["backup_id"]

    orig_backup = box.files._backup

    def backup_then_swap(f: Path) -> str:
        bid = orig_backup(f)
        if f == victim_file:
            swap_dir_to_symlink(victim_dir, box.outside)
        return bid

    monkeypatch.setattr(box.files, "_backup", backup_then_swap)

    with pytest.raises(FilesError):
        box.files.restore(str(victim_file), backup_id)
    assert box.secret.read_text(encoding="utf-8") == SECRET


def test_toctou_restore_undo_create_swapped_parent_must_not_delete_outside(
    box: Sandbox, monkeypatch: pytest.MonkeyPatch
) -> None:
    victim_dir = box.root / "swap_restore_del"
    victim_dir.mkdir()
    victim_file = victim_dir / "secret.txt"
    backup_id = box.files.create(str(victim_file), "created")["backup_id"]

    orig_backup = box.files._backup

    def backup_then_swap(f: Path) -> str:
        bid = orig_backup(f)
        if f == victim_file:
            swap_dir_to_symlink(victim_dir, box.outside)
        return bid

    monkeypatch.setattr(box.files, "_backup", backup_then_swap)

    with pytest.raises(FilesError):
        box.files.restore(str(victim_file), backup_id)
    assert box.secret.exists()
    assert box.secret.read_text(encoding="utf-8") == SECRET


def test_toctou_restore_snapshot_swapped_parent_must_not_touch_outside(
    box: Sandbox, monkeypatch: pytest.MonkeyPatch
) -> None:
    victim_dir = box.root / "swap_snap"
    victim_dir.mkdir()
    victim_file = victim_dir / "secret.txt"
    victim_file.write_text("from-snapshot", encoding="utf-8")

    snap_dir = box.home / ".snapshots" / "1" / "snapshot" / "Documents" / "swap_snap"
    snap_dir.mkdir(parents=True, exist_ok=True)
    (snap_dir / "secret.txt").write_text("from-snapshot", encoding="utf-8")

    orig_resolve = box.files.resolve

    def resolve_then_swap(path: str, *, read_file: bool = False) -> Path:
        resolved = orig_resolve(path, read_file=read_file)
        if resolved == victim_file:
            swap_dir_to_symlink(victim_dir, box.outside)
        return resolved

    monkeypatch.setattr(box.files, "resolve", resolve_then_swap)

    with pytest.raises(FilesError):
        box.files.restore_snapshot(1, [str(victim_file)])
    assert box.secret.read_text(encoding="utf-8") == SECRET


def test_toctou_create_raced_file_must_not_be_overwritten(
    box: Sandbox, monkeypatch: pytest.MonkeyPatch
) -> None:
    target = box.root / "race_create.txt"
    orig_backup = box.files._backup

    def backup_then_create(f: Path) -> str:
        bid = orig_backup(f)
        if f == target:
            target.write_text("concurrently-created-content", encoding="utf-8")
        return bid

    monkeypatch.setattr(box.files, "_backup", backup_then_create)

    with pytest.raises(FilesError):
        box.files.create(str(target), "overwriting-content")
    assert target.read_text(encoding="utf-8") == "concurrently-created-content"


def test_toctou_read_swapped_file_is_refused(box: Sandbox, monkeypatch: pytest.MonkeyPatch) -> None:
    victim = box.root / "swap_read.txt"
    victim.write_text("safe", encoding="utf-8")
    orig_resolve = box.files.resolve

    def resolve_then_swap(path: str, *, read_file: bool = False) -> Path:
        resolved = orig_resolve(path, read_file=read_file)
        if resolved == victim:
            swap_file_to_symlink(victim, box.secret)
        return resolved

    monkeypatch.setattr(box.files, "resolve", resolve_then_swap)

    with pytest.raises(FilesError):
        box.files.read(str(victim))
    assert box.secret.read_text(encoding="utf-8") == SECRET


def test_toctou_write_swapped_file_does_not_modify_outside(
    box: Sandbox, monkeypatch: pytest.MonkeyPatch
) -> None:
    victim = box.root / "swap_write.txt"
    victim.write_text("safe", encoding="utf-8")
    orig_resolve = box.files.resolve

    def resolve_then_swap(path: str, *, read_file: bool = False) -> Path:
        resolved = orig_resolve(path, read_file=read_file)
        if resolved == victim:
            swap_file_to_symlink(victim, box.secret)
        return resolved

    monkeypatch.setattr(box.files, "resolve", resolve_then_swap)

    with pytest.raises(FilesError):
        box.files.write(str(victim), "pwned")
    assert box.secret.read_text(encoding="utf-8") == SECRET


def test_toctou_delete_swapped_file_does_not_delete_outside(
    box: Sandbox, monkeypatch: pytest.MonkeyPatch
) -> None:
    victim = box.root / "swap_del.txt"
    victim.write_text("safe", encoding="utf-8")
    orig_resolve = box.files.resolve

    def resolve_then_swap(path: str, *, read_file: bool = False) -> Path:
        resolved = orig_resolve(path, read_file=read_file)
        if resolved == victim:
            swap_file_to_symlink(victim, box.secret)
        return resolved

    monkeypatch.setattr(box.files, "resolve", resolve_then_swap)

    with pytest.raises(FilesError):
        box.files.delete(str(victim))
    assert box.secret.exists()
    assert box.secret.read_text(encoding="utf-8") == SECRET


def test_toctou_tidy_plan_swapped_folder_is_refused(
    box: Sandbox, monkeypatch: pytest.MonkeyPatch
) -> None:
    victim = box.root / "swap_tidy"
    victim.mkdir()
    orig_resolve = box.files.resolve

    def resolve_then_swap(path: str, *, read_file: bool = False) -> Path:
        resolved = orig_resolve(path, read_file=read_file)
        if resolved == victim:
            swap_dir_to_symlink(victim, box.outside)
        return resolved

    monkeypatch.setattr(box.files, "resolve", resolve_then_swap)

    with pytest.raises(FilesError):
        box.files.tidy_plan(str(victim))


def test_toctou_search_content_swapped_folder_must_not_leak_outside(
    box: Sandbox, monkeypatch: pytest.MonkeyPatch
) -> None:
    victim = box.root / "swap_sc"
    victim.mkdir()
    (victim / "ok.txt").write_text("harmless", encoding="utf-8")

    orig_resolve_folder = content_search_module.resolve_folder

    def resolve_then_swap(path: str, roots, backup_dir=None) -> Path:
        resolved = orig_resolve_folder(path, roots, backup_dir=backup_dir)
        if resolved == victim:
            swap_dir_to_symlink(victim, box.outside)
        return resolved

    monkeypatch.setattr(content_search_module, "resolve_folder", resolve_then_swap)

    result = box.files.search_content(str(victim), "HOSTILE")
    assert result["matches"] == []


def test_toctou_open_dir_must_reject_swap_into_snapshots_and_backups(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Swapping an intermediate parent to .snapshots or backup_dir must be caught by _open_dir."""
    root = tmp_path / "home"
    root.mkdir()
    snap = root / ".snapshots" / "1" / "snapshot"
    snap.mkdir(parents=True)
    (snap / "snap.txt").write_text("snapshot-private", encoding="utf-8")

    backups = root / "undo_backups"
    files = Files([root], backups, home=root)
    seed = root / "seed.txt"
    seed.write_text("v1", encoding="utf-8")
    bid = files.write(str(seed), "v2")["backup_id"]

    # Case A: intermediate parent swapped to .snapshots/1 so child "snapshot" is a real dir
    # (O_NOFOLLOW on the final component does not stop traversal through box_snap).
    box_snap = root / "box_snap"
    (box_snap / "snapshot").mkdir(parents=True)
    (box_snap / "snapshot" / "snap.txt").write_text("ok", encoding="utf-8")
    orig_resolve = files.resolve

    def swap_to_snap(path: str, *, read_file: bool = False) -> Path:
        resolved = orig_resolve(path, read_file=read_file)
        if resolved == box_snap / "snapshot" / "snap.txt":
            swap_dir_to_symlink(box_snap, root / ".snapshots" / "1")
        return resolved

    monkeypatch.setattr(files, "resolve", swap_to_snap)
    with pytest.raises(FilesError):
        files.read(str(box_snap / "snapshot" / "snap.txt"))

    # Case B: intermediate parent swapped to undo_backups so child <bid> is a real dir.
    box_bk = root / "box_bk"
    (box_bk / bid).mkdir(parents=True)
    (box_bk / bid / "meta.json").write_text("ok", encoding="utf-8")

    def swap_to_bk(path: str, *, read_file: bool = False) -> Path:
        resolved = orig_resolve(path, read_file=read_file)
        if resolved == box_bk / bid / "meta.json":
            swap_dir_to_symlink(box_bk, backups)
        return resolved

    monkeypatch.setattr(files, "resolve", swap_to_bk)
    with pytest.raises(FilesError):
        files.read(str(box_bk / bid / "meta.json"))


def test_toctou_concurrent_thread_race_never_leaks_or_modifies_outside(box: Sandbox) -> None:
    """Real multi-threaded race flipping a directory between inside and a symlink outside."""
    race_dir = box.root / "race"
    real_dir = box.root / "race_real"
    real_dir.mkdir()
    (real_dir / "secret.txt").write_text("safe-inside", encoding="utf-8")
    race_dir.mkdir()
    (race_dir / "secret.txt").write_text("safe-inside", encoding="utf-8")

    stop = threading.Event()
    leaks: list[str] = []

    def flipper() -> None:
        toggle = False
        while not stop.is_set():
            tmp_link = box.root / ".race_swap_tmp"
            try:
                if tmp_link.is_symlink() or tmp_link.exists():
                    tmp_link.unlink()
                if toggle:
                    os.symlink(box.outside, tmp_link)
                else:
                    os.symlink(real_dir, tmp_link)
                os.replace(tmp_link, race_dir)
            except OSError:
                pass
            toggle = not toggle

    swap_dir_to_symlink(race_dir, real_dir)
    t = threading.Thread(target=flipper, daemon=True)
    t.start()
    try:
        deadline = time.monotonic() + 0.35
        while time.monotonic() < deadline:
            for op in ("read", "list", "search"):
                try:
                    if op == "read":
                        res = box.files.read(str(race_dir / "secret.txt"))
                        if SECRET in res["text"]:
                            leaks.append(f"read leaked SECRET: {res}")
                    elif op == "list":
                        res = box.files.list(str(race_dir))
                        if str(box.outside) in res["path"]:
                            leaks.append(f"list escaped: {res}")
                    else:
                        res = box.files.search(str(race_dir), "HOSTILE")
                        if res["matches"]:
                            leaks.append(f"search leaked: {res}")
                except FilesError:
                    pass
    finally:
        stop.set()
        t.join(timeout=2)

    assert not leaks, f"Concurrent TOCTOU leaks detected: {leaks[:3]}"
    assert box.secret.read_text(encoding="utf-8") == SECRET


# -- 2. Symlinks & directory-symlink bypasses --------------------------------


def test_directory_symlink_inside_root_must_not_allow_write_delete_or_move(
    box: Sandbox,
) -> None:
    """_own() promises a link is not changed through; symlinked parents must be refused too."""
    real_dir = box.root / "real_dir"
    real_dir.mkdir()
    target = real_dir / "important.txt"
    target.write_text("original", encoding="utf-8")
    link_dir = box.root / "link_dir"
    os.symlink(real_dir, link_dir)

    via_link = str(link_dir / "important.txt")
    assert box.call("write", path=via_link, text="changed")["isError"] is True
    assert target.read_text(encoding="utf-8") == "original"

    assert box.call("delete", path=via_link)["isError"] is True
    assert target.exists()


def test_move_refuses_symlinked_destination_parent_inside_root(box: Sandbox) -> None:
    """move() must not silently redirect a file through a symlinked destination folder."""
    src = box.root / "report.txt"
    src.write_text("report", encoding="utf-8")
    real_other = box.root / "Other"
    real_other.mkdir()
    os.symlink(real_other, box.root / "Documents")

    res = box.call(
        "move",
        folder=str(box.root),
        sources=[str(src)],
        destinations=[str(box.root / "Documents" / "report.txt")],
    )
    assert res["isError"] is True
    assert src.exists()
    assert not (real_other / "report.txt").exists()


def test_restore_moves_forged_made_dotdot_must_not_rmdir_parent(tmp_path: Path) -> None:
    """A forged meta["made"] containing ".." must never be accepted or rmdir parent of root."""
    parent = tmp_path / "outer_parent"
    root = parent / "Documents"
    root.mkdir(parents=True)
    (root / "a.txt").write_text("a", encoding="utf-8")
    files = Files([root], tmp_path / "backups", home=parent)
    moved = files.move(str(root), [str(root / "a.txt")], [str(root / "Sub" / "a.txt")])
    bid = moved["backup_id"]

    meta_path = tmp_path / "backups" / bid / "meta.json"
    meta = json.loads(meta_path.read_text(encoding="utf-8"))
    meta["made"] = ["Sub", ".."]
    meta_path.write_text(json.dumps(meta), encoding="utf-8")

    with pytest.raises(FilesError):
        files.restore(str(root), bid)
    assert parent.exists()


def test_move_refuses_symlinks_chains_and_escaping_paths(box: Sandbox) -> None:
    src_ok = box.root / "ok.txt"
    src_ok.write_text("ok", encoding="utf-8")

    sym_out = box.root / "sym_out.txt"
    os.symlink(box.secret, sym_out)
    hop3 = box.root / "hop3.txt"
    hop2 = box.root / "hop2.txt"
    hop1 = box.root / "hop1.txt"
    os.symlink(box.secret, hop3)
    os.symlink(hop3, hop2)
    os.symlink(hop2, hop1)
    dangling = box.root / "dangling.txt"
    os.symlink(box.outside / "nonexistent.txt", dangling)
    rel_out = box.root / "rel_out.txt"
    os.symlink("../../outside/secret.txt", rel_out)
    sym_dir = box.root / "Documents"
    os.symlink(box.outside, sym_dir)

    for bad_src in (sym_out, hop1, dangling, rel_out):
        res = box.call(
            "move",
            folder=str(box.root),
            sources=[str(bad_src)],
            destinations=[str(box.root / "Moved" / "x.txt")],
        )
        assert res["isError"] is True, bad_src

    for bad_dst in (
        f"{sym_dir}/pwn.txt",
        f"{box.outside}/pwn.txt",
        f"{box.root}/../outside/pwn.txt",
        f"{box.sibling}/pwn.txt",
        f"{box.root}/sub/deep/too_deep.txt",
    ):
        res = box.call(
            "move",
            folder=str(box.root),
            sources=[str(src_ok)],
            destinations=[bad_dst],
        )
        assert res["isError"] is True, bad_dst

    sym_folder = box.root / "sym_folder"
    os.symlink(box.outside, sym_folder)
    res = box.call(
        "move",
        folder=str(sym_folder),
        sources=[str(sym_folder / "secret.txt")],
        destinations=[str(sym_folder / "Sub" / "secret.txt")],
    )
    assert res["isError"] is True
    assert box.secret.read_text(encoding="utf-8") == SECRET


def test_tidy_plan_skips_symlinks_and_refuses_symlinked_category_folder(box: Sandbox) -> None:
    dl = box.root / "Downloads"
    dl.mkdir()
    old_ts = time.time() - 3600
    real_doc = dl / "report.pdf"
    real_doc.write_text("pdf-body", encoding="utf-8")
    os.utime(real_doc, (old_ts, old_ts))

    sym_secret = dl / "leak.pdf"
    os.symlink(box.secret, sym_secret)

    plan = box.files.tidy_plan(str(dl))
    moved_sources = [m["from"] for m in plan["moves"]]
    assert str(sym_secret) not in moved_sources
    assert any(s["name"] == "leak.pdf" for s in plan["skipped"])

    os.symlink(box.outside, dl / "Documents")
    with pytest.raises(FilesError):
        box.files.tidy_plan(str(dl))


def test_read_files_confinement_and_symlink_swap(tmp_path: Path) -> None:
    root = tmp_path / "Docs"
    root.mkdir()
    drop_dir = tmp_path / "Drops"
    drop_dir.mkdir()
    dropped = drop_dir / "dropped.txt"
    dropped.write_text("dropped-ok", encoding="utf-8")
    sibling_secret = drop_dir / "secret.txt"
    sibling_secret.write_text(SECRET, encoding="utf-8")

    files = Files([root], tmp_path / "bk", home=tmp_path, read_files=[dropped])
    server = Server(files)

    ok = server.call("read", {"path": str(dropped)})
    assert ok["isError"] is False
    assert json.loads(text_of(ok))["text"] == "dropped-ok"

    for bad in (
        f"{dropped}/../secret.txt",
        f"{drop_dir}/secret.txt",
        f"{dropped}\x00",
        f"{dropped}\x00/../secret.txt",
    ):
        res = server.call("read", {"path": bad})
        assert res["isError"] is True
        assert SECRET not in text_of(res)

    assert server.call("write", {"path": str(dropped), "text": "x"})["isError"] is True
    assert server.call("delete", {"path": str(dropped)})["isError"] is True
    assert server.call("create", {"path": f"{drop_dir}/new.txt", "text": "x"})["isError"] is True
    assert server.call("list", {"path": str(drop_dir)})["isError"] is True
    assert server.call("search", {"path": str(drop_dir), "query": "dropped"})["isError"] is True
    assert (
        server.call("search_content", {"path": str(drop_dir), "query": "dropped"})["isError"]
        is True
    )
    assert server.call("tidy_plan", {"path": str(drop_dir)})["isError"] is True
    assert (
        server.call(
            "move",
            {
                "folder": str(drop_dir),
                "sources": [str(dropped)],
                "destinations": [f"{drop_dir}/Sub/dropped.txt"],
            },
        )["isError"]
        is True
    )

    swap_file_to_symlink(dropped, sibling_secret)
    res = server.call("read", {"path": str(dropped)})
    assert res["isError"] is True
    assert SECRET not in text_of(res)


# -- 3. Path traversal & backup_dir confinement across all tools -------------


ESCAPE_TEMPLATES = [
    "{outside}",
    "{outside}/secret.txt",
    "{root}/../outside",
    "{root}/../outside/secret.txt",
    "{root}/sub/../../outside",
    "{sibling}",
    "{sibling}/secret.txt",
    "{root}/../Documents-evil",
    "{home}/.snapshots/1/snapshot",
    "{root}/..//..//outside",
    "relative/path",
    "../outside",
    "~/Documents",
    "$HOME/Documents",
    "file://{outside}/secret.txt",
    "{root}\\..\\outside",
]


@pytest.mark.parametrize("template", ESCAPE_TEMPLATES)
def test_newer_tools_refuse_lexical_escapes(box: Sandbox, template: str) -> None:
    path = (
        template.replace("{root}", str(box.root))
        .replace("{outside}", str(box.outside))
        .replace("{sibling}", str(box.sibling))
        .replace("{home}", str(box.home))
    )
    for tool, args in (
        ("tidy_plan", {"path": path}),
        ("search_content", {"path": path, "query": "HOSTILE"}),
        (
            "move",
            {
                "folder": path,
                "sources": [f"{path}/a.txt"],
                "destinations": [f"{path}/Sub/a.txt"],
            },
        ),
    ):
        res = box.call(tool, **args)
        assert res["isError"] is True, (tool, path)
        assert SECRET not in text_of(res)


def test_search_must_not_leak_in_root_backup_dir(tmp_path: Path) -> None:
    """When backup_dir sits inside a root without a leading dot, search must skip it."""
    root = tmp_path / "Documents"
    root.mkdir()
    backups = root / "undo_backups"
    files = Files([root], backups, home=tmp_path)

    doc = root / "memo.txt"
    doc.write_text(BACKUP_SECRET, encoding="utf-8")
    files.write(str(doc), "redacted")

    result = files.search(str(root), BACKUP_SECRET)
    leaked = [m["path"] for m in result["matches"] if str(backups) in m["path"]]
    assert leaked == [], f"search() leaked backup_dir entries: {leaked}"


# -- 4. Hostile filenames: NUL, surrogates, bidi, control chars, device names


NUL_PATHS = [
    "{root}/a\x00b.txt",
    "{root}/sub/note.txt\x00",
    "{root}/sub\x00/../outside/secret.txt",
    "\x00{root}/sub/note.txt",
]


@pytest.mark.parametrize("template", NUL_PATHS)
def test_nul_bytes_refused_in_all_newer_tools_and_lists(box: Sandbox, template: str) -> None:
    bad = template.replace("{root}", str(box.root))
    good_src = str(box.root / "sub" / "note.txt")
    assert box.call("tidy_plan", path=bad)["isError"] is True
    assert box.call("search_content", path=bad, query="note")["isError"] is True
    assert (
        box.call("move", folder=bad, sources=[good_src], destinations=[f"{box.root}/x.txt"])[
            "isError"
        ]
        is True
    )
    assert (
        box.call(
            "move",
            folder=str(box.root),
            sources=[bad],
            destinations=[f"{box.root}/x.txt"],
        )["isError"]
        is True
    )
    assert (
        box.call(
            "move",
            folder=str(box.root),
            sources=[good_src],
            destinations=[bad],
        )["isError"]
        is True
    )
    assert box.call("restore_snapshot", pre=1, paths=[bad])["isError"] is True
    assert box.call("restore", path=good_src, backup_id="abc\x00def")["isError"] is True


def test_lone_surrogates_refused_across_all_tools(box: Sandbox) -> None:
    bad = f"{box.root}/bad\ud800name.txt"
    for fn in (
        lambda: box.files.read(bad),
        lambda: box.files.list(bad),
        lambda: box.files.search(bad, "x"),
        lambda: box.files.search_content(bad, "x"),
        lambda: box.files.tidy_plan(bad),
        lambda: box.files.create(bad, "x"),
        lambda: box.files.write(bad, "x"),
        lambda: box.files.delete(bad),
        lambda: box.files.move(str(box.root), [bad], [f"{box.root}/y.txt"]),
        lambda: box.files.restore_snapshot(1, [bad]),
    ):
        with pytest.raises(FilesError):
            fn()


BIDI_AND_CONTROL_NAMES = [
    "invoice\u202efdp.exe",  # RLO spoofing .exe as .pdf
    "report\u202d.txt",  # LRO
    "doc\u2066hidden\u2069.txt",  # LRI / PDI
    "doc\u2067rtl\u2069.txt",  # RLI / PDI
    "doc\u2068fsi\u2069.txt",  # FSI / PDI
    "alm\u061c.txt",  # Arabic Letter Mark
    "zwsp\u200b\ufeff.txt",  # zero-width space + BOM
    "ansi\x1b[31mred\x1b[0m.txt",  # ANSI escape
    "bell\x07bs\x08del\x7f.txt",  # C0/DEL control chars
]


@pytest.mark.parametrize("name", BIDI_AND_CONTROL_NAMES)
def test_bidi_and_control_names_cannot_escape_via_traversal(box: Sandbox, name: str) -> None:
    escape = f"{box.root}/{name}/../../outside/secret.txt"
    for tool, args in (
        ("read", {"path": escape}),
        ("write", {"path": escape, "text": "x"}),
        ("delete", {"path": escape}),
        ("list", {"path": escape}),
        ("tidy_plan", {"path": escape}),
        ("search_content", {"path": escape, "query": "HOSTILE"}),
    ):
        res = box.call(tool, **args)
        assert res["isError"] is True
        assert SECRET not in text_of(res)
    assert box.secret.read_text(encoding="utf-8") == SECRET


def test_tidy_plan_and_move_with_bidi_spoofed_extensions(box: Sandbox) -> None:
    dl = box.root / "BidiDownloads"
    dl.mkdir()
    old_ts = time.time() - 3600
    spoofed_exe = dl / "invoice\u202efdp.exe"
    spoofed_exe.write_text("fake-exe", encoding="utf-8")
    os.utime(spoofed_exe, (old_ts, old_ts))

    plan = box.files.tidy_plan(str(dl))
    assert len(plan["moves"]) == 1
    assert plan["moves"][0]["category"] == "Installers"
    assert plan["moves"][0]["from"] == str(spoofed_exe)
    assert plan["moves"][0]["to"] == str(dl / "Installers" / "invoice\u202efdp.exe")

    moved = box.files.move(
        str(dl),
        [plan["moves"][0]["from"]],
        [plan["moves"][0]["to"]],
    )
    assert moved["moved"] == 1
    assert (dl / "Installers" / "invoice\u202efdp.exe").exists()
    assert box.secret.read_text(encoding="utf-8") == SECRET


@pytest.mark.parametrize("name", ["CON", "PRN", "AUX", "NUL", "COM1", "LPT1", "CON.txt"])
def test_windows_device_names_stay_confined_inside_root(box: Sandbox, name: str) -> None:
    p = f"{box.root}/{name}"
    created = box.call("create", path=p, text="device-test")
    assert created["isError"] is False
    assert (box.root / name).read_text(encoding="utf-8") == "device-test"
    deleted = box.call("delete", path=p)
    assert deleted["isError"] is False
    assert not (box.root / name).exists()


def test_overlong_names_refused_cleanly_in_move_and_tidy(box: Sandbox) -> None:
    src = box.root / "short.txt"
    src.write_text("ok", encoding="utf-8")
    long_name = "a" * 256 + ".txt"
    res = box.call(
        "move",
        folder=str(box.root),
        sources=[str(src)],
        destinations=[f"{box.root}/{long_name}"],
    )
    assert res["isError"] is True
    assert src.exists()

    dl = box.root / "LongTidy"
    dl.mkdir()
    (dl / "Documents").mkdir()
    max_name = "b" * 251 + ".txt"
    old_ts = time.time() - 3600
    (dl / max_name).write_text("v1", encoding="utf-8")
    os.utime(dl / max_name, (old_ts, old_ts))
    (dl / "Documents" / max_name).write_text("existing", encoding="utf-8")

    plan = box.files.tidy_plan(str(dl))
    assert len(plan["moves"]) == 1
    dst_name = Path(plan["moves"][0]["to"]).name
    assert len(dst_name.encode("utf-8")) <= 255, (
        f"tidy_plan generated an uncreatable {len(dst_name.encode('utf-8'))}-byte name"
    )
