# SPDX-License-Identifier: Apache-2.0
"""Safety of restoring and backing up through the backup MCP server, with the real restic.

The server (``vilna_mcp_backup``) is wired, in this process, to the real ``vilna-backup``
command line, and that runs the real ``restic`` program against a repository in a
temporary folder. Nothing leaves the machine and no system program is started: the
only programs used are ``restic``, and ``unshare``/``mount`` for the small file
systems that stand in for a full disk.

What is checked:

* a restore through the assistant goes into a new folder only, so a newer file that
  is already there is never replaced, quietly or otherwise; restoring over the home
  folder (``restore --in-place``, for the person only) lists what it would replace
  and does nothing when the person says no;
* a damaged repository (flipped bits, a cut pack, a missing pack, a broken index,
  snapshot or config) ends in an error, leaves the live files as they were and leaves
  no half-written file that looks whole;
* a full disk (a small tmpfs) during a backup or a restore ends in an error, keeps the
  earlier backups restorable and does not damage the live files;
* targets and paths outside the home folder, through ``..``, absolute paths,
  symbolic links, odd characters, FIFOs, sockets and hard links, are refused or stay
  inside the home folder.

"""

from __future__ import annotations

import contextlib
import hashlib
import io
import json
import os
import random
import shutil
import socket
import stat
import subprocess
import sys
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

_ROOT = Path(__file__).resolve().parents[3]
for _src in (_ROOT / "mcp" / "backup" / "src", _ROOT / "backup" / "src"):
    if _src.is_dir() and str(_src) not in sys.path:
        sys.path.append(str(_src))

# The RPM of this server is checked alone, without the sources next to it.
pytest.importorskip("vilna_backup", reason="the vilna_backup sources are not here")

from vilna_backup import cli, keys  # noqa: E402
from vilna_backup.plan import Layout  # noqa: E402
from vilna_backup.service import Backup  # noqa: E402
from vilna_backup.settings import parse_destination  # noqa: E402

from vilna_mcp_backup.server import Server  # noqa: E402

pytestmark = pytest.mark.skipif(shutil.which("restic") is None, reason="restic not installed")

DAY = 86400


class NoSystemd:
    """systemctl and friends are not run; every call is answered as done."""

    def __call__(self, cmd, **kw):
        return subprocess.CompletedProcess(cmd, 0, "", "")


class Env:
    def __init__(self, root: Path, backup: Backup, home: Path, layout: Layout) -> None:
        self.root = root
        self.backup = backup
        self.home = home
        self.layout = layout
        self.repo = root / "usb"
        self.server = wire(backup)

    def target(self, *parts: str) -> str:
        return str(self.home.joinpath(*parts))


def wire(backup: Backup) -> Server:
    """A ``Server`` whose program is ``vilna_backup.cli.main`` in this process."""
    Backup.from_env = classmethod(lambda cls: backup)  # type: ignore[method-assign]

    def program(cmd, **kw):
        out, err = io.StringIO(), io.StringIO()
        code: Any = 0
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            try:
                code = cli.main(list(cmd[1:]))
            except SystemExit as e:
                code = e.code if isinstance(e.code, int) else 2
            except Exception as e:  # a crashed program ends with this line of its traceback
                code = 1
                print(f"{type(e).__name__}: {e}", file=sys.stderr)
        return subprocess.CompletedProcess(cmd, code, out.getvalue(), err.getvalue())

    return Server(["vilna-backup"], program)


def make_env(root: Path, *, big: bool = False, preset: str = "documents") -> Env:
    home = root / "home"
    (home / "Documents" / "sub").mkdir(parents=True)
    (home / "Documents" / "a.txt").write_text("old-a", encoding="utf-8")
    (home / "Documents" / "b.txt").write_text("old-b", encoding="utf-8")
    (home / "Documents" / "sub" / "c.txt").write_text("old-c", encoding="utf-8")
    if big:
        rnd = random.Random(253)
        for name in ("big1.bin", "big2.bin"):
            (home / "Documents" / name).write_bytes(
                bytes(rnd.randrange(256) for _ in range(300_000))
            )
    layout = Layout.from_env({}, home=home)
    backup = Backup(
        layout=layout,
        store=keys.FileStore(root / "keys"),
        settings_file=layout.config / "vilna-backup" / "settings.json",
        state=layout.state / "vilna-backup",
        run_cmd=NoSystemd(),
    )
    env = Env(root, backup, home, layout)
    if preset != "documents":
        backup.set_paths(preset=preset, by_assistant=False)
    recovery = backup.set_up(parse_destination(str(env.repo)))
    backup.confirm_recovery(recovery)
    record = backup.run()
    assert record["ok"], record
    return env


@pytest.fixture
def env(tmp_path: Path, monkeypatch) -> Env:
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    return make_env(tmp_path)


def call(server: Server, name: str, args: dict | None = None) -> dict:
    return server.handle(
        {
            "jsonrpc": "2.0",
            "id": 1,
            "method": "tools/call",
            "params": {"name": name, "arguments": args or {}},
        }
    )["result"]


def restore(env: Env, target: str, **extra: Any) -> dict:
    return call(env.server, "restore", {"target": target, **extra})


def error_text(result: dict) -> str:
    assert result["isError"] is True, result
    return result["content"][0]["text"]


def digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def snapshot_tree(base: Path, *, skip: tuple[str, ...] = ()) -> dict[str, str]:
    """Every entry under ``base``: content hash, link target or kind."""
    out: dict[str, str] = {}
    for d, dirs, files in os.walk(base):
        for name in dirs + files:
            p = Path(d) / name
            rel = str(p.relative_to(base))
            if any(rel == s or rel.startswith(s + "/") for s in skip):
                continue
            st = os.lstat(p)
            if stat.S_ISLNK(st.st_mode):
                out[rel] = "link:" + os.readlink(p)
            elif stat.S_ISDIR(st.st_mode):
                out[rel] = "dir"
            elif stat.S_ISREG(st.st_mode):
                out[rel] = f"file:{digest(p)}"
            else:
                out[rel] = f"other:{stat.S_IFMT(st.st_mode)}"
    return out


LIVE_SKIP = (".cache", ".local/state")


def live(env: Env) -> dict[str, str]:
    return snapshot_tree(env.home, skip=LIVE_SKIP)


def drop_restic_cache(env: Env) -> None:
    shutil.rmtree(env.home / ".cache" / "restic", ignore_errors=True)


def packs(env: Env) -> list[Path]:
    found = [p for p in (env.repo / "data").rglob("*") if p.is_file()]
    return sorted(found, key=lambda p: p.stat().st_size)


def rewrite(path: Path, change: Callable[[bytes], bytes]) -> None:
    path.chmod(0o600)  # restic keeps repository files read-only
    path.write_bytes(change(path.read_bytes()))


def flip_middle(d: bytes) -> bytes:
    mid = len(d) // 2
    return d[:mid] + bytes([d[mid] ^ 0xFF]) + d[mid + 1 :]


# --------------------------------------------------------------------------------------
# Restore never overwrites a newer file quietly
# --------------------------------------------------------------------------------------


def test_restore_into_a_folder_with_a_newer_file_is_refused_and_the_file_stays(env: Env):
    newer = env.home / "Documents" / "a.txt"
    newer.write_text("newer-live", encoding="utf-8")
    before = live(env)
    text = error_text(restore(env, env.target("Documents")))
    assert "not empty" in text
    assert newer.read_text() == "newer-live"
    assert live(env) == before


def test_restore_into_a_folder_that_holds_only_a_newer_file_of_the_same_name_is_refused(env: Env):
    folder = env.home / "OnlyNewer"
    folder.mkdir()
    (folder / "a.txt").write_text("newer", encoding="utf-8")
    text = error_text(restore(env, str(folder), path="Documents/a.txt"))
    assert "not empty" in text
    assert (folder / "a.txt").read_text() == "newer"


def test_a_second_restore_into_the_same_folder_does_not_replace_what_was_changed_there(env: Env):
    target = env.home / "R"
    assert restore(env, str(target))["isError"] is False
    changed = target / "Documents" / "a.txt"
    changed.write_text("edited-after-restore", encoding="utf-8")
    assert "not empty" in error_text(restore(env, str(target)))
    assert changed.read_text() == "edited-after-restore"


def test_restore_into_an_empty_folder_brings_back_the_backed_up_content(env: Env):
    target = env.home / "R"
    target.mkdir()
    result = restore(env, str(target))
    assert result["isError"] is False
    assert (target / "Documents" / "a.txt").read_text() == "old-a"
    assert (target / "Documents" / "sub" / "c.txt").read_text() == "old-c"


def test_restore_keeps_the_live_files_where_they_are(env: Env):
    before = live(env)
    assert restore(env, env.target("R"))["isError"] is False
    after = live(env)
    assert {k: v for k, v in after.items() if k != "R" and not k.startswith("R/")} == before


def test_the_assistant_cannot_ask_for_a_restore_over_files(env: Env):
    for extra in ({"overwrite": "always"}, {"in_place": True}, {"force": True}):
        before = live(env)
        text = error_text(restore(env, env.target("Documents"), **extra))
        assert "unknown arguments" in text
        assert live(env) == before
    listed = env.server.handle({"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}})
    names = {t["name"] for t in listed["result"]["tools"]}
    assert "restore_in_place" not in names


def test_in_place_over_the_command_line_in_json_mode_is_refused(env: Env):
    (env.home / "Documents" / "a.txt").write_text("newer-live", encoding="utf-8")
    before = live(env)
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        code = cli.main(["--json", "restore", "--in-place"])
    assert code != 0
    assert live(env) == before


def changed_home(env: Env) -> dict[str, Path]:
    """a.txt becomes newer, b.txt keeps its time but changes, c.txt becomes older and changes."""
    time.sleep(1.1)
    a = env.home / "Documents" / "a.txt"
    a.write_text("newer-live", encoding="utf-8")
    b = env.home / "Documents" / "b.txt"
    st = b.stat()
    b.write_text("same-time-other-text", encoding="utf-8")
    os.utime(b, ns=(st.st_atime_ns, st.st_mtime_ns))
    c = env.home / "Documents" / "sub" / "c.txt"
    c.write_text("older-other-text", encoding="utf-8")
    os.utime(c, (st.st_atime - 30 * DAY, st.st_mtime - 30 * DAY))
    return {"a": a, "b": b, "c": c}


def test_in_place_preview_lists_every_file_that_differs_whatever_its_time(env: Env):
    files = changed_home(env)
    preview = env.backup.preview_in_place()
    assert sorted(preview["replaced"]) == sorted(str(p) for p in files.values())


def test_in_place_declined_changes_nothing(env: Env):
    changed_home(env)
    before = live(env)
    out = env.backup.restore_in_place(confirm=lambda replaced, new: False)
    assert out["restored"] is False
    assert live(env) == before


def test_in_place_confirmed_replaces_only_what_the_preview_listed(env: Env):
    files = changed_home(env)
    seen: list[str] = []

    def yes(replaced: list[str], new: int) -> bool:
        seen.extend(replaced)
        return True

    out = env.backup.restore_in_place(confirm=yes)
    assert out["restored"] is True
    assert sorted(seen) == sorted(str(p) for p in files.values())
    assert files["a"].read_text() == "old-a"
    assert files["b"].read_text() == "old-b"
    assert files["c"].read_text() == "old-c"


def test_in_place_lists_again_what_changed_before_it_asks(env: Env):
    a = env.home / "Documents" / "a.txt"
    a.write_text("changed", encoding="utf-8")
    shown = env.backup.preview_in_place()["replaced"]
    (env.home / "Documents" / "b.txt").write_text("changed-too", encoding="utf-8")
    out = env.backup.restore_in_place(confirm=lambda replaced, new: set(replaced) <= set(shown))
    assert out["restored"] is False
    assert (env.home / "Documents" / "b.txt").read_text() == "changed-too"


def test_in_place_does_not_replace_a_file_that_became_newer_while_the_person_answered(env: Env):
    a = env.home / "Documents" / "a.txt"
    a.write_text("changed", encoding="utf-8")
    b = env.home / "Documents" / "b.txt"

    def yes_but_b_changed_meanwhile(replaced: list[str], new: int) -> bool:
        b.write_text("newer-while-answering", encoding="utf-8")
        return True

    env.backup.restore_in_place(confirm=yes_but_b_changed_meanwhile)
    assert b.read_text() == "newer-while-answering"


def test_in_place_replaces_a_symlink_with_the_file_and_leaves_its_target_alone(env: Env):
    victim = env.root / "victim.txt"
    victim.write_text("victim", encoding="utf-8")
    a = env.home / "Documents" / "a.txt"
    a.unlink()
    a.symlink_to(victim)
    env.backup.restore_in_place(confirm=lambda replaced, new: True)
    assert victim.read_text() == "victim"
    assert not a.is_symlink()
    assert a.read_text() == "old-a"


def test_in_place_does_not_write_through_a_folder_symlink_out_of_the_home(env: Env):
    outside = env.root / "outside_docs"
    outside.mkdir()
    (outside / "a.txt").write_text("outside-a", encoding="utf-8")
    shutil.rmtree(env.home / "Documents")
    (env.home / "Documents").symlink_to(outside)
    env.backup.restore_in_place(confirm=lambda replaced, new: True)
    assert (outside / "a.txt").read_text() == "outside-a"
    assert sorted(os.listdir(outside)) == ["a.txt"]


def test_a_symlink_target_to_an_empty_folder_inside_the_home_does_not_fill_that_folder(env: Env):
    real = env.home / "real_empty"
    real.mkdir()
    link = env.home / "lnk"
    link.symlink_to(real)
    result = restore(env, str(link))
    # Either refused, or the link itself is replaced; the folder it pointed to stays empty.
    assert os.listdir(real) == []
    if result["isError"] is False:
        assert not link.is_symlink()


# --------------------------------------------------------------------------------------
# A damaged backup
# --------------------------------------------------------------------------------------


def damage_flip_bits(env: Env) -> None:
    for p in packs(env):
        rewrite(p, flip_middle)


def flip_quarter(d: bytes) -> bytes:
    at = len(d) // 4
    return d[:at] + bytes([d[at] ^ 0xFF]) + d[at + 1 :]


def damage_flip_data(env: Env) -> None:
    # A quarter in is always inside a big file. The middle may be one of the small
    # files restic packed between the two, which a restore need not read at all.
    for p in packs(env):
        if p.stat().st_size > 100_000:
            rewrite(p, flip_quarter)


def damage_truncate(env: Env) -> None:
    for p in packs(env):
        rewrite(p, lambda d: d[: len(d) // 2])


def damage_missing_pack(env: Env) -> None:
    packs(env)[-1].unlink()


def damage_index(env: Env) -> None:
    for p in (env.repo / "index").iterdir():
        rewrite(p, lambda d: b"garbage")


def damage_snapshot(env: Env) -> None:
    for p in (env.repo / "snapshots").iterdir():
        rewrite(p, lambda d: b"{not json")


def damage_config(env: Env) -> None:
    rewrite(env.repo / "config", lambda d: b"garbage")


def damage_missing_snapshots(env: Env) -> None:
    for p in (env.repo / "snapshots").iterdir():
        p.unlink()


DAMAGES = {
    "flip_bits": damage_flip_bits,
    "truncated_packs": damage_truncate,
    "missing_pack": damage_missing_pack,
    "broken_index": damage_index,
    "broken_snapshot": damage_snapshot,
    "broken_config": damage_config,
    "no_snapshots": damage_missing_snapshots,
}


@pytest.mark.parametrize("damage", sorted(DAMAGES))
def test_a_damaged_backup_fails_the_restore_and_leaves_the_live_files_alone(env: Env, damage):
    DAMAGES[damage](env)
    drop_restic_cache(env)
    before = live(env)
    error_text(restore(env, env.target("R")))
    after = live(env)
    assert after == before


@pytest.mark.parametrize("damage", sorted(DAMAGES))
def test_a_damaged_backup_fails_the_in_place_restore_and_leaves_the_live_files_alone(
    env: Env, damage
):
    (env.home / "Documents" / "a.txt").write_text("live-a", encoding="utf-8")
    DAMAGES[damage](env)
    drop_restic_cache(env)
    before = live(env)
    with pytest.raises(Exception):  # noqa: B017 - any failure is fine, damage is not
        env.backup.restore_in_place(confirm=lambda replaced, new: True)
    assert live(env) == before


@pytest.mark.parametrize(
    "damage",
    [
        "broken_index",
        "broken_config",
        "broken_snapshot",
    ],
)
def test_a_damaged_backup_that_cannot_be_read_makes_no_target_folder(env: Env, damage):
    DAMAGES[damage](env)
    drop_restic_cache(env)
    error_text(restore(env, env.target("R")))
    assert not (env.home / "R").exists()


BIG_FILES = ("a.txt", "big1.bin", "big2.bin")


def damaged_big_env(tmp_path: Path) -> tuple[Env, dict[str, str]]:
    env = make_env(tmp_path, big=True)
    originals = {n: digest(env.home / "Documents" / n) for n in BIG_FILES}
    damage_flip_data(env)
    drop_restic_cache(env)
    return env, originals


def test_a_damaged_data_pack_is_reported_and_never_restores_wrong_content(
    tmp_path: Path, monkeypatch
):
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    env, originals = damaged_big_env(tmp_path)
    target = env.home / "R"
    error_text(restore(env, str(target)))
    for p in target.rglob("*"):
        if p.is_file() and p.name in originals:
            assert digest(p) == originals[p.name], p


def test_a_failed_restore_of_a_damaged_backup_leaves_no_half_restored_folder(
    tmp_path: Path, monkeypatch
):
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    env, _originals = damaged_big_env(tmp_path)
    error_text(restore(env, env.target("R")))
    assert not (env.home / "R").exists()


def test_a_failed_in_place_restore_of_a_damaged_backup_leaves_no_half_written_file(
    tmp_path: Path, monkeypatch
):
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    env = make_env(tmp_path, big=True)
    originals = {n: digest(env.home / "Documents" / n) for n in BIG_FILES}
    for name in BIG_FILES:
        (env.home / "Documents" / name).write_bytes(b"damaged")
    damage_flip_data(env)
    drop_restic_cache(env)
    before = {n: digest(env.home / "Documents" / n) for n in BIG_FILES}
    with pytest.raises(Exception):  # noqa: B017 - any failure is fine, damage is not
        env.backup.restore_in_place(confirm=lambda replaced, new: True)
    for name in BIG_FILES:
        now = digest(env.home / "Documents" / name)
        assert now in (before[name], originals[name]), name


# --------------------------------------------------------------------------------------
# A full disk
# --------------------------------------------------------------------------------------

SPACE_CHILD = r"""
import hashlib, json, os, random, subprocess, sys
from pathlib import Path
sys.path[:0] = sys.argv[2].split(os.pathsep)
from vilna_backup import keys
from vilna_backup.plan import Layout
from vilna_backup.service import Backup
from vilna_backup.settings import parse_destination

scenario, root = sys.argv[1], Path(sys.argv[3])

class NoSystemd:
    def __call__(self, cmd, **kw):
        return subprocess.CompletedProcess(cmd, 0, "", "")

def digest(p):
    return hashlib.sha256(p.read_bytes()).hexdigest()

def mount(path, size):
    path.mkdir(parents=True, exist_ok=True)
    subprocess.run(["mount", "-t", "tmpfs", "-o", "size=" + size, "tmpfs", str(path)], check=True)

def fill(path, leave):
    st = os.statvfs(path)
    free = st.f_bavail * st.f_frsize
    if free > leave:
        (Path(path) / "filler").write_bytes(b"f" * (free - leave))

def setup(base, big=True):
    home = base / "home"
    (home / "Documents").mkdir(parents=True)
    (home / "Documents" / "a.txt").write_text("old-a")
    rnd = random.Random(253)
    if big:
        for n in ("big1.bin", "big2.bin"):
            (home / "Documents" / n).write_bytes(bytes(rnd.randrange(256) for _ in range(300_000)))
    layout = Layout.from_env({}, home=home)
    os.environ["HOME"] = str(home)
    os.environ["XDG_CONFIG_HOME"] = str(layout.config)
    b = Backup(layout=layout, store=keys.FileStore(base / "keys"),
               settings_file=layout.config / "vilna-backup" / "settings.json",
               state=layout.state / "vilna-backup", run_cmd=NoSystemd())
    rec = b.set_up(parse_destination(str(base / "usb")))
    b.confirm_recovery(rec)
    assert b.run()["ok"]
    return b, home

out = {}
if scenario == "restore_new_folder":
    b, home = setup(root)
    mount(home / "small", "1m")
    fill(home / "small", 200_000)
    try:
        b.restore_to_new_folder(str(home / "small" / "R"))
        out["error"] = None
    except Exception as e:
        out["error"] = type(e).__name__ + ": " + str(e)
    t = home / "small" / "R"
    out["target_exists"] = t.exists()
    out["wrong"] = [n for n in ("a.txt", "big1.bin", "big2.bin")
                    if (t / "Documents" / n).is_file()
                    and (t / "Documents" / n).stat().st_size != 0
                    and digest(t / "Documents" / n) != digest(home / "Documents" / n)]
    out["live_ok"] = (home / "Documents" / "a.txt").read_text() == "old-a"
elif scenario == "restore_in_place":
    mount(root, "3m")
    b, home = setup(root)
    for n in ("big1.bin", "big2.bin"):
        (home / "Documents" / n).write_bytes(b"damaged")
    (home / "Documents" / "a.txt").write_text("NEWER")
    names = ("a.txt", "big1.bin", "big2.bin")
    out["before"] = {n: digest(home / "Documents" / n) for n in names}
    fill(root, 150_000)
    try:
        b.restore_in_place(confirm=lambda replaced, new: True)
        out["error"] = None
    except Exception as e:
        out["error"] = type(e).__name__ + ": " + str(e)
    out["after"] = {n: [digest(home / "Documents" / n), (home / "Documents" / n).stat().st_size]
                    for n in names}
    out["temps"] = [str(p) for p in home.rglob("*restic-tmp*")]
elif scenario == "backup":
    mount(root / "usb", "3m")
    b, home = setup(root, big=False)
    rnd = random.Random(7)
    results = []
    for i in range(1, 14):
        (home / "Documents" / ("f%d.bin" % i)).write_bytes(
            bytes(rnd.randrange(256) for _ in range(400_000)))
        try:
            results.append(bool(b.run()["ok"]))
        except Exception as e:
            results.append(type(e).__name__ + ": " + str(e)[-80:])
        if sum(1 for x in results if x is not True) >= 2:
            break
    out["results"] = results
    out["temps"] = [str(p.relative_to(root / "usb")) for p in (root / "usb").rglob("*tmp*")]
    locks = root / "usb" / "locks"
    out["locks"] = len(list(locks.iterdir())) if locks.exists() else 0
    try:
        b.restore_to_new_folder(str(home / "R"))
        out["restore_ok"] = True
        files = [p for p in (home / "R" / "Documents").iterdir() if p.is_file()]
        out["restored_files"] = len(files)
        out["same"] = all(digest(p) == digest(home / "Documents" / p.name) for p in files)
    except Exception as e:
        out["restore_ok"] = type(e).__name__ + ": " + str(e)[:120]
print(json.dumps(out))
"""


def run_space_scenario(scenario: str, tmp_path: Path) -> dict:
    if shutil.which("unshare") is None or shutil.which("mount") is None:
        pytest.skip("unshare or mount not available")
    root = tmp_path / "space"
    root.mkdir()
    paths = os.pathsep.join([str(_ROOT / "backup" / "src"), str(_ROOT / "mcp" / "backup" / "src")])
    proc = subprocess.run(
        ["unshare", "-Urm", sys.executable, "-c", SPACE_CHILD, scenario, paths, str(root)],
        capture_output=True,
        text=True,
        timeout=300,
    )
    if proc.returncode != 0 and (
        "Operation not permitted" in proc.stderr or "denied" in proc.stderr
    ):
        pytest.skip("user namespaces are not available")
    assert proc.returncode == 0, proc.stderr[-2000:]
    return json.loads(proc.stdout.strip().splitlines()[-1])


def test_a_full_disk_during_a_restore_into_a_new_folder_is_an_error_and_keeps_live_files(
    tmp_path: Path,
):
    out = run_space_scenario("restore_new_folder", tmp_path)
    assert out["error"] is not None
    assert out["live_ok"] is True


def test_a_full_disk_during_a_restore_into_a_new_folder_leaves_no_file_cut_short(tmp_path: Path):
    out = run_space_scenario("restore_new_folder", tmp_path)
    assert out["error"] is not None
    assert out["wrong"] == []


def test_a_full_disk_during_a_restore_into_a_new_folder_leaves_no_partial_folder(tmp_path: Path):
    out = run_space_scenario("restore_new_folder", tmp_path)
    assert out["error"] is not None
    assert out["target_exists"] is False


def test_a_full_disk_during_an_in_place_restore_is_an_error(tmp_path: Path):
    out = run_space_scenario("restore_in_place", tmp_path)
    assert out["error"] is not None
    assert out["temps"] == []


def test_a_full_disk_during_an_in_place_restore_does_not_cut_live_files_short(tmp_path: Path):
    out = run_space_scenario("restore_in_place", tmp_path)
    original_sizes = {"big1.bin": 300_000, "big2.bin": 300_000}
    for name, size in original_sizes.items():
        after_hash, after_size = out["after"][name]
        # Either the old live content stays, or the whole backed-up file is back.
        assert after_hash == out["before"][name] or after_size == size, name


def test_a_full_disk_during_a_backup_is_an_error_and_earlier_backups_stay_restorable(
    tmp_path: Path,
):
    out = run_space_scenario("backup", tmp_path)
    results = out["results"]
    assert results[0] is True
    assert any(x is not True for x in results)
    assert all("no space" in x for x in results if x is not True)
    assert out["temps"] == []
    assert out["locks"] == 0
    assert out["restore_ok"] is True
    assert out["restored_files"] > 0
    assert out["same"] is True


# --------------------------------------------------------------------------------------
# Paths outside the folder
# --------------------------------------------------------------------------------------


def outside_snapshot(env: Env) -> dict[str, str]:
    return snapshot_tree(env.root, skip=("home", "usb", "keys"))


@pytest.mark.parametrize(
    "make",
    [
        lambda h, r: "/",
        lambda h, r: "/etc",
        lambda h, r: "/tmp/d253-restore",
        lambda h, r: str(h),
        lambda h, r: str(h) + "/",
        lambda h, r: str(h) + "/.",
        lambda h, r: str(h) + "-other/R",
        lambda h, r: str(h / ".." / "outside"),
        lambda h, r: str(h / "Documents" / ".." / ".." / "outside"),
        lambda h, r: str(h) + "/R/../../outside",
        lambda h, r: str(r / "outside"),
        lambda h, r: "relative/R",
        lambda h, r: "~/R",
        lambda h, r: "/proc/self/cwd/R",
    ],
)
def test_a_target_outside_the_home_is_refused_and_nothing_is_written(env: Env, make):
    (env.root / "outside").mkdir()
    before_root = outside_snapshot(env)
    before_home = live(env)
    error_text(restore(env, make(env.home, env.root)))
    assert outside_snapshot(env) == before_root
    assert live(env) == before_home


@pytest.mark.parametrize("bad", ["\x00", "\n", "\r"])
def test_a_target_with_a_nul_or_line_break_is_refused(env: Env, bad):
    before = live(env)
    error_text(restore(env, env.target("R") + bad + "/etc"))
    assert live(env) == before
    assert not (env.home / "R").exists()


@pytest.mark.parametrize("name", ["..\\\\..\\\\outside", "%2e%2e/outside", "..%2foutside"])
def test_windows_and_encoded_dot_dot_are_only_names_inside_the_home(env: Env, name):
    (env.root / "outside").mkdir()
    before_root = outside_snapshot(env)
    result = restore(env, str(env.home) + "/" + name)
    assert outside_snapshot(env) == before_root
    if result["isError"] is False:
        assert Path(result["structuredContent"]["target"]).is_relative_to(env.home)


def test_a_target_symlink_to_a_folder_outside_the_home_is_refused(env: Env):
    outside = env.root / "outside"
    outside.mkdir()
    (env.home / "lnk").symlink_to(outside)
    error_text(restore(env, env.target("lnk")))
    assert os.listdir(outside) == []
    assert (env.home / "lnk").is_symlink()


def test_a_parent_symlink_to_a_folder_outside_the_home_is_refused(env: Env):
    outside = env.root / "outside"
    outside.mkdir()
    (env.home / "pl").symlink_to(outside)
    error_text(restore(env, env.target("pl", "R")))
    assert os.listdir(outside) == []


def test_a_parent_symlink_inside_the_home_restores_inside_the_home(env: Env):
    (env.home / "realdir").mkdir()
    (env.home / "pl").symlink_to(env.home / "realdir")
    assert restore(env, env.target("pl", "R"))["isError"] is False
    assert (env.home / "realdir" / "R" / "Documents" / "a.txt").read_text() == "old-a"


def test_a_dangling_symlink_out_of_the_home_is_refused_and_creates_nothing_there(env: Env):
    (env.home / "lnk").symlink_to(env.root / "outside" / "new")
    error_text(restore(env, env.target("lnk")))
    assert not (env.root / "outside").exists()


@pytest.mark.parametrize("where", ["lnk", "pl/R"])
def test_a_dangling_symlink_inside_the_home_is_an_error_and_stays_a_link(env: Env, where):
    link = env.home / where.split("/")[0]
    link.symlink_to(env.home / "nowhere")
    error_text(restore(env, env.target(*where.split("/"))))
    assert link.is_symlink()
    assert not (env.home / "nowhere").exists()


def test_a_symlink_loop_in_the_target_is_an_error(env: Env):
    (env.home / "l1").symlink_to(env.home / "l2")
    (env.home / "l2").symlink_to(env.home / "l1")
    error_text(restore(env, env.target("l1", "R")))
    assert (env.home / "l1").is_symlink() and (env.home / "l2").is_symlink()


def test_a_target_whose_parent_is_a_file_is_an_error(env: Env):
    error_text(restore(env, env.target("Documents", "a.txt", "R")))
    assert (env.home / "Documents" / "a.txt").read_text() == "old-a"


def test_a_target_name_that_is_too_long_is_an_error(env: Env):
    error_text(restore(env, env.target("n" * 300)))


@pytest.mark.parametrize("kind", ["fifo", "socket", "hardlink", "file"])
def test_a_target_that_is_not_a_folder_is_refused(env: Env, kind):
    target = env.home / "thing"
    sock = None
    if kind == "fifo":
        os.mkfifo(target)
    elif kind == "socket":
        sock = socket.socket(socket.AF_UNIX)
        sock.bind(str(target))
    elif kind == "hardlink":
        os.link(env.home / "Documents" / "a.txt", target)
    else:
        target.write_text("file", encoding="utf-8")
    try:
        error_text(restore(env, str(target)))
    finally:
        if sock is not None:
            sock.close()
    assert (env.home / "Documents" / "a.txt").read_text() == "old-a"
    if kind == "fifo":
        assert stat.S_ISFIFO(os.lstat(target).st_mode)


@pytest.mark.parametrize(
    "path",
    ["../x", "a/../../x", "..", "/..", "a/..", "/", "///", "a/b/../../../c", "Documents/../b.txt"],
)
def test_a_path_that_climbs_out_of_the_backup_is_refused(env: Env, path):
    error_text(restore(env, env.target("R"), path=path))
    assert not (env.home / "R").exists()


@pytest.mark.parametrize(
    "path",
    ["..\\\\..\\\\etc", "%2e%2e/etc", "/etc/hostname", "Documents/\u202ea.txt", "no/such/file"],
)
def test_an_odd_path_restores_nothing_outside_the_target(env: Env, path):
    before_root = outside_snapshot(env)
    result = restore(env, env.target("R"), path=path)
    assert outside_snapshot(env) == before_root
    target = env.home / "R"
    if result["isError"] is False and target.exists():
        for p in target.rglob("*"):
            assert p.is_relative_to(target)
            assert not str(p.resolve()).startswith("/etc/")


def test_links_fifos_and_hard_links_in_the_backup_come_back_as_they_were(
    tmp_path: Path, monkeypatch
):
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    home = tmp_path / "home"
    (home / "Documents").mkdir(parents=True)
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "secret.txt").write_text("outside-secret", encoding="utf-8")
    env = make_env(tmp_path, preset="home")
    (home / "Documents" / "to_out").symlink_to(outside)
    (home / "Documents" / "to_file").symlink_to(outside / "secret.txt")
    os.link(home / "Documents" / "a.txt", home / "Documents" / "hard.txt")
    os.mkfifo(home / "Documents" / "fifo")
    assert env.backup.run()["ok"]
    target = home / "R"
    assert restore(env, str(target))["isError"] is False
    docs = target / "Documents"
    assert (docs / "to_out").is_symlink() and os.readlink(docs / "to_out") == str(outside)
    assert (docs / "to_file").is_symlink()
    assert stat.S_ISFIFO(os.lstat(docs / "fifo").st_mode)
    assert os.stat(docs / "hard.txt").st_ino == os.stat(docs / "a.txt").st_ino
    assert (outside / "secret.txt").read_text() == "outside-secret"
    assert sorted(os.listdir(outside)) == ["secret.txt"]
