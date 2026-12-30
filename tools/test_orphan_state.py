#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Tests of tools/orphan_state.py (D325): folders under /var/lib of removed accounts.

Every tree is made up here, in a temporary folder: invented accounts and
files. Nothing needs root or the network, and nothing outside the temporary
folder is read or changed.
"""

from __future__ import annotations

import json
import os
import stat
import subprocess
import sys
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent
TOOL = HERE / "orphan_state.py"
sys.path.insert(0, str(HERE))

import orphan_state as ors  # noqa: E402

SERVICES = ("gloxi", "sandro", "vilna-mcp-calendar", "vilna-mcp-reminders")

PASSWD = """\
root:x:0:0:root:/root:/bin/bash
bin:x:1:1:bin:/bin:/usr/sbin/nologin
nobody:x:65534:65534:nobody:/var/empty:/usr/sbin/nologin
sandro:x:476:476:Sandro:/var/lib/sandro:/usr/sbin/nologin
olena:x:1000:1000:Olena:/home/user:/bin/bash
taras:x:1001:1001:Taras:/home/user:/bin/bash
gloxi-1000:x:47100:469::/var/lib/gloxi/1000:/usr/sbin/nologin
gloxi-1001:x:47101:469::/var/lib/gloxi/1001:/usr/sbin/nologin
"""


def run(root: Path, *args: str, env_on: bool = True, passwd: Path | None = None):
    env = {"PATH": os.environ.get("PATH", ""), "LC_ALL": "C.UTF-8"}
    if env_on:
        env["VILNA_ORPHAN_STATE"] = "1"
    cmd = [sys.executable, str(TOOL), "--root", str(root), *args]
    if passwd is not None:
        cmd += ["--passwd", str(passwd)]
    proc = subprocess.run(cmd, capture_output=True, env=env, timeout=120, check=False)
    out = proc.stdout.decode("utf-8", "replace")
    err = proc.stderr.decode("utf-8", "replace")
    return proc.returncode, out, err


def run_json(root: Path, *args: str, **kw):
    code, out, err = run(root, "--json", *args, **kw)
    return code, json.loads(out) if out.strip() else None, err


def make_root(tmp_path: Path, passwd: str | bytes = PASSWD) -> Path:
    root = tmp_path / "root"
    (root / "etc").mkdir(parents=True)
    data = passwd.encode() if isinstance(passwd, str) else passwd
    (root / "etc" / "passwd").write_bytes(data)
    for s in SERVICES:
        (root / "var" / "lib" / s).mkdir(parents=True)
    return root


def put(root: Path, service: str, name: str, files: dict[str, str] | None = None) -> Path:
    d = root / "var" / "lib" / service / name
    d.mkdir(parents=True)
    for rel, text in (files or {"state.json": "{}"}).items():
        p = d / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text)
    return d


def snapshot(base: Path) -> dict[str, tuple]:
    """Everything under base: type, mode, size, mtime, link target or content."""
    out: dict[str, tuple] = {}
    for dirpath, dirnames, filenames in os.walk(base, followlinks=False):
        for name in dirnames + filenames:
            p = Path(dirpath) / name
            st = os.lstat(p)
            extra: object = None
            if stat.S_ISLNK(st.st_mode):
                extra = os.readlink(p)
            elif stat.S_ISREG(st.st_mode):
                extra = p.read_bytes()
            rel = os.fsencode(str(p.relative_to(base))).decode("ascii", "backslashreplace")
            out[rel] = (stat.S_IFMT(st.st_mode), st.st_mode, st.st_size, st.st_mtime_ns, extra)
    return out


def kinds(data) -> dict[str, str]:
    return {f["path"]: f["kind"] for f in data["findings"]}


# ------------------------------------------------------------ basics


def test_enable_env_declared():
    assert ors.ENABLE_ENV == "VILNA_ORPHAN_STATE"


def test_flag_off_exits_2_and_changes_nothing(tmp_path):
    root = make_root(tmp_path)
    put(root, "gloxi", "1005")
    before = snapshot(root)
    code, out, err = run(root, "--delete", "--yes", env_on=False)
    assert code == 2 and "VILNA_ORPHAN_STATE" in err and out == ""
    assert snapshot(root) == before


@pytest.mark.parametrize("value", ["0", "", "off", "2"])
def test_flag_other_values_are_off(tmp_path, value):
    root = make_root(tmp_path)
    proc = subprocess.run(
        [sys.executable, str(TOOL), "--root", str(root)],
        capture_output=True,
        env={"PATH": os.environ.get("PATH", ""), "VILNA_ORPHAN_STATE": value},
        timeout=60,
        check=False,
    )
    assert proc.returncode == 2


def test_enable_option_turns_it_on(tmp_path):
    root = make_root(tmp_path)
    code, _, _ = run(root, "--enable", env_on=False)
    assert code == 0


def test_state_roots_match_people_py():
    people = HERE.parent / "gloxi" / "src" / "gloxi" / "people.py"
    if not people.is_file():
        pytest.skip("gloxi/src/gloxi/people.py not present")
    text = people.read_text(encoding="utf-8")
    line = next(ln for ln in text.splitlines() if ln.startswith("STATE = "))
    names = tuple(part.strip().strip('"') for part in line.split("(", 1)[1].rstrip(")").split(","))
    assert tuple(n for n in names if n) == ors.STATE_SERVICES


def test_nothing_found(tmp_path):
    root = make_root(tmp_path)
    put(root, "gloxi", "1000")
    put(root, "sandro", "1001")
    code, data, _ = run_json(root)
    assert code == 0 and data["orphans"] == 0 and data["findings"] == []


def test_orphan_in_each_state_folder(tmp_path):
    root = make_root(tmp_path)
    for s in SERVICES:
        put(root, s, "1007", {"a/b.txt": "x", "c.txt": "y"})
    put(root, "gloxi", "1000")
    code, data, _ = run_json(root)
    assert code == 1
    assert data["orphans"] == 4
    assert kinds(data) == {f"/var/lib/{s}/1007": "orphan" for s in SERVICES}
    assert all(f["entries"] == 3 for f in data["findings"])
    assert all(f["action"] == "would_remove" for f in data["findings"])


def test_dry_run_changes_nothing(tmp_path):
    root = make_root(tmp_path)
    put(root, "gloxi", "1007")
    put(root, "sandro", "1008.removed-20261201-101112")
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "canary").write_text("keep")
    (root / "var" / "lib" / "sandro" / "1009").symlink_to(outside)
    before = snapshot(tmp_path)
    code, out, _ = run(root)
    assert code == 1 and "dry run" in out
    assert snapshot(tmp_path) == before


def test_uid_reused_by_new_user_is_not_orphan(tmp_path):
    root = make_root(tmp_path, PASSWD + "nova:x:1007:1007:Nova:/home/user:/bin/bash\n")
    put(root, "gloxi", "1007")
    code, data, _ = run_json(root)
    assert code == 0 and data["findings"] == []


def test_disabled_account_keeps_its_folder(tmp_path):
    root = make_root(tmp_path, PASSWD + "old:x:1007:1007:Old:/home/user:/usr/sbin/nologin\n")
    put(root, "gloxi", "1007")
    code, data, _ = run_json(root)
    assert code == 0 and data["findings"] == []


def test_system_uid_and_nobody_skipped(tmp_path):
    root = make_root(tmp_path)
    put(root, "gloxi", "42")
    put(root, "sandro", "0")
    put(root, "sandro", "65534")
    code, data, _ = run_json(root)
    assert code == 0
    assert kinds(data) == {
        "/var/lib/gloxi/42": "skip_system",
        "/var/lib/sandro/0": "skip_system",
        "/var/lib/sandro/65534": "skip_nobody",
    }


def test_kept_folder_reported_but_never_removed(tmp_path):
    root = make_root(tmp_path)
    kept = put(root, "sandro", "1007.removed-20261201-101112")
    code, data, _ = run_json(root, "--delete", "--yes")
    assert code == 1 and data["kept"] == 1 and data["removed"] == 0
    assert kinds(data) == {"/var/lib/sandro/1007.removed-20261201-101112": "kept"}
    assert kept.is_dir()


def test_kept_folder_of_live_uid_still_reported(tmp_path):
    root = make_root(tmp_path)
    put(root, "gloxi", "1000.removed-20261201-101112")
    code, data, _ = run_json(root)
    assert code == 1 and data["kept"] == 1


@pytest.mark.parametrize("name", ["1007.removed-x", "models", "gloxi-1007", "01007", "cache"])
def test_other_names_ignored(tmp_path, name):
    root = make_root(tmp_path)
    put(root, "gloxi", name)
    code, data, _ = run_json(root)
    assert code == 0 and data["findings"] == []


def test_missing_state_folders_are_fine(tmp_path):
    root = tmp_path / "root"
    (root / "etc").mkdir(parents=True)
    (root / "etc" / "passwd").write_text(PASSWD)
    code, data, _ = run_json(root)
    assert code == 0 and data["orphans"] == 0


# ------------------------------------------------------------ deletion


def test_delete_needs_yes(tmp_path):
    root = make_root(tmp_path)
    d = put(root, "gloxi", "1007")
    before = snapshot(root)
    code, _, err = run(root, "--delete")
    assert code == 2 and "--yes" in err
    assert d.is_dir() and snapshot(root) == before


def test_yes_without_delete_is_usage_error(tmp_path):
    root = make_root(tmp_path)
    code, _, _ = run(root, "--yes")
    assert code == 2


def test_delete_removes_only_orphans(tmp_path):
    root = make_root(tmp_path)
    orphan = put(root, "gloxi", "1007", {"a/b/c.txt": "x", "link": "unused"})
    live = put(root, "gloxi", "1000")
    system = put(root, "sandro", "42")
    kept = put(root, "sandro", "1007.removed-20261201-101112")
    code, data, _ = run_json(root, "--delete", "--yes")
    assert code == 1 and data["removed"] == 1 and data["dry_run"] is False
    assert not orphan.exists()
    assert live.is_dir() and system.is_dir() and kept.is_dir()
    code, data, _ = run_json(root)
    assert code == 1 and data["orphans"] == 0 and data["kept"] == 1  # only the kept folder is left


@pytest.mark.skipif(hasattr(os, "geteuid") and os.geteuid() == 0, reason="root ignores file modes")
def test_delete_interrupted_then_rerun(tmp_path):
    root = make_root(tmp_path)
    orphan = put(root, "gloxi", "1007", {"a.txt": "x", "locked/b.txt": "y", "locked/c.txt": "z"})
    locked = orphan / "locked"
    locked.chmod(0o500)
    try:
        code, data, _ = run_json(root, "--delete", "--yes")
        assert code == 1
        assert data["findings"][0]["action"] == "remove_failed"
        assert orphan.is_dir() and locked.is_dir()
    finally:
        locked.chmod(0o700)
    code, data, _ = run_json(root, "--delete", "--yes")
    assert code == 1 and data["removed"] == 1
    assert not orphan.exists()


@pytest.mark.skipif(hasattr(os, "geteuid") and os.geteuid() == 0, reason="root ignores file modes")
def test_read_only_state_folder(tmp_path):
    root = make_root(tmp_path)
    orphan = put(root, "gloxi", "1007")
    parent = root / "var" / "lib" / "gloxi"
    parent.chmod(0o500)
    try:
        code, data, _ = run_json(root)
        assert code == 1 and data["orphans"] == 1
        code, data, _ = run_json(root, "--delete", "--yes")
        assert code == 1 and data["findings"][0]["action"] == "remove_failed"
        assert orphan.is_dir()
    finally:
        parent.chmod(0o700)


# ------------------------------------------------------------ hostile


def test_symlink_to_outside_with_canary(tmp_path):
    root = make_root(tmp_path)
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "canary").write_text("keep me")
    (root / "var" / "lib" / "gloxi" / "1007").symlink_to(outside)
    code, data, _ = run_json(root, "--delete", "--yes")
    assert code == 0
    assert kinds(data) == {"/var/lib/gloxi/1007": "refused_link"}
    assert (outside / "canary").read_text() == "keep me"
    assert (root / "var" / "lib" / "gloxi" / "1007").is_symlink()


def test_symlink_inside_orphan_is_not_followed(tmp_path):
    root = make_root(tmp_path)
    outside = tmp_path / "outside"
    (outside / "deep").mkdir(parents=True)
    (outside / "deep" / "canary").write_text("keep me")
    orphan = put(root, "sandro", "1007")
    (orphan / "out").symlink_to(outside)
    (orphan / "file-link").symlink_to(outside / "deep" / "canary")
    code, data, _ = run_json(root, "--delete", "--yes")
    assert code == 1 and data["removed"] == 1
    assert not orphan.exists()
    assert (outside / "deep" / "canary").read_text() == "keep me"


def test_symlink_loop(tmp_path):
    root = make_root(tmp_path)
    orphan = put(root, "gloxi", "1007")
    (orphan / "loop").symlink_to(orphan)
    (orphan / "self").symlink_to("self")
    g = root / "var" / "lib" / "sandro" / "1008"
    g.symlink_to(root / "var" / "lib" / "sandro" / "1009")
    (root / "var" / "lib" / "sandro" / "1009").symlink_to(g)
    code, data, _ = run_json(root, "--delete", "--yes")
    assert code == 1 and data["removed"] == 1
    assert kinds(data)["/var/lib/sandro/1008"] == "refused_link"
    assert kinds(data)["/var/lib/sandro/1009"] == "refused_link"
    assert not orphan.exists()
    assert g.is_symlink()


def test_state_root_is_symlink(tmp_path):
    root = make_root(tmp_path)
    outside = tmp_path / "outside"
    (outside / "1007").mkdir(parents=True)
    (outside / "1007" / "canary").write_text("keep me")
    g = root / "var" / "lib" / "gloxi"
    g.rmdir()
    g.symlink_to(outside)
    before = snapshot(tmp_path)
    code, _, err = run(root, "--delete", "--yes")
    assert code == 2 and "symbolic link" in err
    assert snapshot(tmp_path) == before


def test_var_lib_is_symlink(tmp_path):
    root = make_root(tmp_path)
    outside = tmp_path / "outside"
    (outside / "gloxi" / "1007").mkdir(parents=True)
    lib = root / "var" / "lib"
    for s in SERVICES:
        (lib / s).rmdir()
    lib.rmdir()
    lib.symlink_to(outside)
    code, _, err = run(root)
    assert code == 2 and "symbolic link" in err
    assert (outside / "gloxi" / "1007").is_dir()


def test_root_itself_is_symlink(tmp_path):
    root = make_root(tmp_path)
    link = tmp_path / "link"
    link.symlink_to(root)
    code, _, _ = run(link)
    assert code == 2


def test_dotdot_in_paths_refused(tmp_path):
    root = make_root(tmp_path)
    code, _, err = run(root / "var" / "..")
    assert code == 2 and ".." in err
    code, _, err = run(root, passwd=root / "etc" / ".." / "etc" / "passwd")
    assert code == 2


def test_uid_dir_is_a_file(tmp_path):
    root = make_root(tmp_path)
    f = root / "var" / "lib" / "gloxi" / "1007"
    f.write_text("not a folder")
    code, data, _ = run_json(root, "--delete", "--yes")
    assert code == 0
    assert kinds(data) == {"/var/lib/gloxi/1007": "refused_type"}
    assert f.read_text() == "not a folder"


def test_fifo_named_as_uid(tmp_path):
    root = make_root(tmp_path)
    os.mkfifo(root / "var" / "lib" / "gloxi" / "1007")
    code, data, _ = run_json(root)
    assert code == 0 and kinds(data) == {"/var/lib/gloxi/1007": "refused_type"}


@pytest.mark.parametrize(
    "bad",
    [
        "olena:x:1000:1000:Olena:/home/user:/bin/bash\nbroken line\n",
        "olena:x:abc:1000:Olena:/home/user:/bin/bash\n",
        "olena:x::1000:Olena:/home/user:/bin/bash\n",
        ":x:1000:1000:Olena:/home/user:/bin/bash\n",
        "olena:x:1000:1000:Olena:/home/user\n",
    ],
)
def test_malformed_passwd_refused(tmp_path, bad):
    root = make_root(tmp_path, PASSWD + bad)
    d = put(root, "gloxi", "1007")
    code, _, err = run(root, "--delete", "--yes")
    assert code == 2 and "passwd" in err
    assert d.is_dir()


def test_empty_passwd_refused(tmp_path):
    root = make_root(tmp_path, "# only a comment\n")
    put(root, "gloxi", "1007")
    code, _, err = run(root)
    assert code == 2 and "no accounts" in err


def test_missing_passwd_refused(tmp_path):
    root = make_root(tmp_path)
    (root / "etc" / "passwd").unlink()
    code, _, _ = run(root)
    assert code == 2


def test_passwd_symlink_refused(tmp_path):
    root = make_root(tmp_path)
    real = tmp_path / "real-passwd"
    real.write_text(PASSWD)
    (root / "etc" / "passwd").unlink()
    (root / "etc" / "passwd").symlink_to(real)
    code, _, _ = run(root)
    assert code == 2


def test_huge_passwd_refused(tmp_path):
    filler = "".join(
        f"user{i}:x:{20000 + i}:{20000 + i}::{'/home/user'}:/bin/bash\n" for i in range(120000)
    )
    root = make_root(tmp_path, PASSWD + filler)
    assert (root / "etc" / "passwd").stat().st_size > ors.MAX_PASSWD_BYTES
    code, _, err = run(root)
    assert code == 2 and "larger" in err


def test_long_passwd_line_refused(tmp_path):
    root = make_root(tmp_path, PASSWD + "x" * 5000 + "\n")
    code, _, err = run(root)
    assert code == 2 and "longer" in err


def test_non_utf8_names(tmp_path):
    root = make_root(tmp_path, PASSWD.encode() + b"caf\xe9:x:1003:1003::/home/user:/bin/bash\n")
    g = root / "var" / "lib" / "gloxi"
    os.mkdir(os.fsencode(g) + b"/\xff\xfe")
    put(root, "gloxi", "1003")
    put(root, "gloxi", "1007")
    code, out, err = run(root, "--json")
    assert code == 1, err
    data = json.loads(out)
    assert kinds(data) == {"/var/lib/gloxi/1007": "orphan"}
    code, out, err = run(root)
    assert code == 1 and "Traceback" not in err


def test_control_characters_in_names_are_escaped(tmp_path):
    root = make_root(tmp_path)
    os.mkdir(os.fsencode(root / "var" / "lib" / "gloxi") + b"/\x1b[31mred")
    code, out, _ = run(root)
    assert code == 0 and "\x1b" not in out


def test_too_many_entries(tmp_path, monkeypatch):
    root = make_root(tmp_path)
    for i in range(5):
        put(root, "gloxi", f"name{i}")
    monkeypatch.setattr(ors, "MAX_ENTRIES", 3)
    fd, _ = ors.open_root(str(root))
    try:
        with pytest.raises(ors.InputError) as e:
            ors.scan(fd, {0, 1000})
        assert e.value.key == "too_many"
    finally:
        os.close(fd)


@pytest.mark.parametrize("lang", ["uk", "en", "es"])
def test_languages(tmp_path, lang):
    root = make_root(tmp_path)
    put(root, "gloxi", "1007")
    code, out, _ = run(root, "--lang", lang)
    assert code == 1 and "/var/lib/gloxi/1007" in out
    word = {"uk": "сирота", "en": "orphan:", "es": "huérfana"}[lang]
    assert word in out


def test_unknown_language_is_usage_error(tmp_path):
    root = make_root(tmp_path)
    code, _, _ = run(root, "--lang", "de")
    assert code == 2


def test_unknown_option_is_usage_error(tmp_path):
    root = make_root(tmp_path)
    code, _, _ = run(root, "--frobnicate")
    assert code == 2


def test_flag_off_message_in_ukrainian(tmp_path):
    root = make_root(tmp_path)
    code, _, err = run(root, "--lang", "uk", env_on=False)
    assert code == 2 and "вимкнено" in err


def test_list_roots_works_without_flag():
    proc = subprocess.run(
        [sys.executable, str(TOOL), "--list-roots"],
        capture_output=True,
        text=True,
        env={"PATH": os.environ.get("PATH", "")},
        timeout=60,
        check=False,
    )
    assert proc.returncode == 0
    assert proc.stdout.split() == [f"/var/lib/{s}" for s in SERVICES]


def test_folder_swapped_for_link_before_removal(tmp_path):
    """Between the scan and the removal the orphan is replaced by a link outside."""
    root = make_root(tmp_path)
    outside = tmp_path / "outside"
    (outside / "1007").mkdir(parents=True)
    (outside / "1007" / "canary").write_text("keep me")
    put(root, "gloxi", "1007")
    fd, _ = ors.open_root(str(root))
    try:
        report = ors.scan(fd, ors.read_passwd(str(root / "etc" / "passwd")))
        assert [f.kind for f in report.findings] == ["orphan"]
        target = root / "var" / "lib" / "gloxi" / "1007"
        (target / "state.json").unlink()
        target.rmdir()
        target.symlink_to(outside / "1007")
        ok = ors.remove_orphans(fd, report, str(root / "etc" / "passwd"))
    finally:
        os.close(fd)
    assert not ok and report.findings[0].action == "remove_failed"
    assert (outside / "1007" / "canary").read_text() == "keep me"
    assert target.is_symlink()


def test_account_appears_before_removal(tmp_path):
    root = make_root(tmp_path)
    orphan = put(root, "gloxi", "1007")
    fd, _ = ors.open_root(str(root))
    try:
        report = ors.scan(fd, ors.read_passwd(str(root / "etc" / "passwd")))
        with (root / "etc" / "passwd").open("a") as f:
            f.write("nova:x:1007:1007:Nova:/home/user:/bin/bash\n")
        ok = ors.remove_orphans(fd, report, str(root / "etc" / "passwd"))
    finally:
        os.close(fd)
    assert not ok and report.findings[0].action == "remove_failed"
    assert orphan.is_dir()


def test_uid_folder_on_another_file_system(tmp_path, monkeypatch):
    """A mount point cannot be made without root, so the device number is faked."""
    root = make_root(tmp_path)
    orphan = put(root, "gloxi", "1007")
    real_stat = os.stat

    def fake_stat(path, *args, **kw):
        st = real_stat(path, *args, **kw)
        if path == "1007" and kw.get("dir_fd") is not None:
            fields = list(st)
            fields[2] = st.st_dev + 1
            return os.stat_result(fields)
        return st

    monkeypatch.setattr(ors.os, "stat", fake_stat)
    fd, _ = ors.open_root(str(root))
    try:
        report = ors.scan(fd, {0, 1000})
    finally:
        os.close(fd)
    assert [(f.name, f.kind) for f in report.findings] == [("1007", "refused_mount")]
    assert orphan.is_dir()
