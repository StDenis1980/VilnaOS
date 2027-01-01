# SPDX-License-Identifier: Apache-2.0
"""Tests for the local word index (D373, first step of #781)."""

from __future__ import annotations

import json
import os
import sqlite3
import stat
import subprocess
import sys
from pathlib import Path

import pytest

from vilna_mcp_files import word_index as wi

SRC = Path(wi.__file__).resolve().parent.parent


@pytest.fixture(autouse=True)
def _on(monkeypatch):
    monkeypatch.setenv(wi.ENABLE_ENV, "1")


@pytest.fixture
def tree(tmp_path):
    root = tmp_path / "allowed"
    docs = root / "docs"
    docs.mkdir(parents=True)
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "secret-note.txt").write_text("outsideword zebra", encoding="utf-8")
    (docs / "rent.txt").write_text("документи про оренду квартири", encoding="utf-8")
    (docs / "song.md").write_text("La canción española suena", encoding="utf-8")
    (docs / "notes.txt").write_text("meeting notes about the garden", encoding="utf-8")
    return {
        "root": root,
        "docs": docs,
        "outside": outside,
        "index": tmp_path / "state" / "word-index",
    }


def build(tree, folders=None, roots=None):
    return wi.build(
        [str(f) for f in (folders or [tree["docs"]])],
        roots=roots or [tree["root"]],
        index_dir=tree["index"],
    )


def paths(results):
    return sorted(Path(r["path"]).name for r in results)


def find(tree, query, **kw):
    return wi.search(query, index_dir=tree["index"], **kw)


def indexed_paths(tree):
    con = sqlite3.connect(tree["index"] / wi.INDEX_NAME)
    try:
        return sorted(Path(r[0]).name for r in con.execute("SELECT path FROM files"))
    finally:
        con.close()


# -- flag and FTS5 ---------------------------------------------------------


def test_module_under_test_is_this_tree():
    # In the rpm %check the module is imported from the build root, not from the sources.
    tree = os.environ.get("RPM_BUILD_ROOT") or Path(__file__).resolve().parent.parent
    assert Path(wi.__file__).resolve().is_relative_to(Path(tree).resolve())


def test_off_by_default(tree, monkeypatch):
    monkeypatch.delenv(wi.ENABLE_ENV, raising=False)
    with pytest.raises(wi.WordIndexDisabled):
        build(tree)
    assert not tree["index"].exists()


@pytest.mark.parametrize("value", ["", "0", "true", "yes", "on"])
def test_only_exact_1_turns_it_on(tree, monkeypatch, value):
    monkeypatch.setenv(wi.ENABLE_ENV, value)
    with pytest.raises(wi.WordIndexDisabled):
        build(tree)


def test_no_fts5_is_said_honestly(tree, monkeypatch):
    monkeypatch.setattr(wi, "fts5_available", lambda: False)
    with pytest.raises(wi.WordIndexDisabled, match="FTS5"):
        build(tree)
    assert not tree["index"].exists()


def test_fts5_is_available_here():
    assert wi.fts5_available()


# -- boundaries ------------------------------------------------------------


def test_indexes_only_chosen_folder(tree):
    (tree["root"] / "other.txt").write_text("garden elsewhere", encoding="utf-8")
    build(tree)
    assert indexed_paths(tree) == ["notes.txt", "rent.txt", "song.md"]


def test_folder_outside_roots_refused(tree):
    with pytest.raises(wi.WordIndexError, match="outside"):
        build(tree, folders=[tree["outside"]])
    assert not tree["index"].exists()


def test_dotdot_escape_refused(tree):
    with pytest.raises(wi.WordIndexError, match="outside"):
        build(tree, folders=[str(tree["docs"] / ".." / ".." / "outside")])


def test_dotdot_inside_is_fine(tree):
    build(tree, folders=[str(tree["root"] / "docs" / ".." / "docs")])
    assert len(indexed_paths(tree)) == 3


def test_relative_folder_refused(tree):
    with pytest.raises(wi.WordIndexError, match="absolute"):
        build(tree, folders=["docs"])


def test_chosen_symlink_folder_refused_even_inside(tree):
    (tree["root"] / "alias").symlink_to(tree["docs"])
    with pytest.raises(wi.WordIndexError, match="symbolic link"):
        build(tree, folders=[tree["root"] / "alias"])


def test_chosen_symlink_to_outside_refused(tree):
    (tree["root"] / "out").symlink_to(tree["outside"])
    with pytest.raises(wi.WordIndexError):
        build(tree, folders=[tree["root"] / "out"])


def test_symlinked_files_and_folders_inside_not_followed(tree):
    (tree["docs"] / "link.txt").symlink_to(tree["outside"] / "secret-note.txt")
    (tree["docs"] / "linkdir").symlink_to(tree["outside"])
    (tree["docs"] / "self.txt").symlink_to(tree["docs"] / "rent.txt")
    build(tree)
    assert indexed_paths(tree) == ["notes.txt", "rent.txt", "song.md"]
    assert find(tree, "zebra") == []
    assert find(tree, "outsideword") == []


def test_snapshot_folder_refused(tree):
    snap = tree["root"] / ".snapshots" / "1"
    snap.mkdir(parents=True)
    with pytest.raises(wi.WordIndexError):
        build(tree, folders=[snap])


def test_backup_dir_refused(tree):
    backups = tree["root"] / "undo"
    backups.mkdir()
    with pytest.raises(wi.WordIndexError):
        wi.build([str(backups)], roots=[tree["root"]], index_dir=tree["index"], backup_dir=backups)


def test_index_dir_inside_allowed_folder_refused(tree):
    with pytest.raises(wi.WordIndexError, match="outside the allowed"):
        wi.build([str(tree["docs"])], roots=[tree["root"]], index_dir=tree["root"] / "idx")


def test_index_dir_symlink_refused(tree, tmp_path):
    real = tmp_path / "real"
    real.mkdir()
    link = tmp_path / "idxlink"
    link.symlink_to(real)
    with pytest.raises(wi.WordIndexError, match="symbolic link"):
        wi.build([str(tree["docs"])], roots=[tree["root"]], index_dir=link)


# -- skipped files ---------------------------------------------------------

SECRET_NAMES = [
    ".env",
    ".env.local",
    "keys.env",
    "id_rsa",
    "id_ed25519.pub.txt",
    "server.pem",
    "private.key",
    "passwords.txt",
    "my-secrets.md",
    "api_token.txt",
    "credentials.csv",
    "wallet.txt",
]
NOT_SECRET_NAMES = ["keyboard.txt", "monkey.md", "secretary.txt", "toronto.txt", "envy.txt"]


@pytest.mark.parametrize("name", SECRET_NAMES)
def test_secret_looking_files_skipped(tree, name):
    (tree["docs"] / name).write_text("hiddenword", encoding="utf-8")
    build(tree)
    assert name not in indexed_paths(tree)
    assert find(tree, "hiddenword") == []


@pytest.mark.parametrize("name", NOT_SECRET_NAMES)
def test_ordinary_names_are_not_taken_for_secrets(tree, name):
    (tree["docs"] / name).write_text("plainword", encoding="utf-8")
    build(tree)
    assert name in indexed_paths(tree)


def test_hidden_files_and_folders_skipped(tree):
    (tree["docs"] / ".hidden.txt").write_text("hiddenword", encoding="utf-8")
    ssh = tree["docs"] / ".ssh"
    ssh.mkdir()
    (ssh / "config.txt").write_text("hiddenword", encoding="utf-8")
    git = tree["docs"] / ".git"
    git.mkdir()
    (git / "COMMIT.txt").write_text("hiddenword", encoding="utf-8")
    build(tree)
    assert find(tree, "hiddenword") == []


def test_secret_folder_skipped(tree):
    d = tree["docs"] / "secrets"
    d.mkdir()
    (d / "a.txt").write_text("hiddenword", encoding="utf-8")
    build(tree)
    assert find(tree, "hiddenword") == []


def test_binary_and_huge_and_other_formats_skipped(tree):
    (tree["docs"] / "bin.txt").write_bytes(b"binaryword\x00\x01\x02")
    (tree["docs"] / "latin.txt").write_bytes("latinword".encode("latin-1") + b"\xff\xfe")
    (tree["docs"] / "huge.txt").write_text("hugeword " * 300_000, encoding="utf-8")
    (tree["docs"] / "pic.png").write_bytes(b"pngword")
    (tree["docs"] / "prog.py").write_text("pyword", encoding="utf-8")
    os.mkfifo(tree["docs"] / "pipe.txt")
    build(tree)
    assert indexed_paths(tree) == ["notes.txt", "rent.txt", "song.md"]


# -- privacy of the index --------------------------------------------------


def test_index_permissions(tree):
    old = os.umask(0o022)
    try:
        build(tree)
    finally:
        os.umask(old)
    assert stat.S_IMODE(os.stat(tree["index"]).st_mode) == 0o700
    for p in tree["index"].iterdir():
        assert stat.S_IMODE(os.stat(p).st_mode) == 0o600, p.name


def test_permissions_fixed_on_refresh(tree):
    build(tree)
    os.chmod(tree["index"], 0o755)
    os.chmod(tree["index"] / wi.INDEX_NAME, 0o644)
    build(tree)
    assert stat.S_IMODE(os.stat(tree["index"]).st_mode) == 0o700
    assert stat.S_IMODE(os.stat(tree["index"] / wi.INDEX_NAME).st_mode) == 0o600


def test_default_index_dir_is_in_state_home(monkeypatch, tmp_path):
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "st"))
    monkeypatch.delenv(wi.INDEX_DIR_ENV, raising=False)
    assert wi.default_index_dir() == tmp_path / "st" / "vilna" / "word-index"


def test_delete_all_leaves_nothing(tree):
    build(tree)
    find(tree, "garden")
    result = wi.delete_all(index_dir=tree["index"])
    assert result["deleted"] is True
    assert not tree["index"].exists()
    assert not tree["index"].parent.joinpath("word-index").exists()
    assert list(tree["index"].parent.iterdir()) == []


def test_delete_all_works_when_off(tree, monkeypatch):
    build(tree)
    monkeypatch.delenv(wi.ENABLE_ENV)
    wi.delete_all(index_dir=tree["index"])
    assert not tree["index"].exists()


def test_delete_all_refuses_foreign_folder(tmp_path):
    d = tmp_path / "photos"
    d.mkdir()
    (d / "a.jpg").write_bytes(b"x")
    with pytest.raises(wi.WordIndexError):
        wi.delete_all(index_dir=d)
    assert (d / "a.jpg").exists()


def test_delete_all_without_index(tree):
    assert wi.delete_all(index_dir=tree["index"]) == {"deleted": False, "left": []}


def test_build_refuses_foreign_folder(tree):
    tree["index"].mkdir(parents=True)
    (tree["index"] / "keep.txt").write_text("x", encoding="utf-8")
    with pytest.raises(wi.WordIndexError):
        build(tree)
    assert (tree["index"] / "keep.txt").exists()


# -- refresh ---------------------------------------------------------------


def test_changed_file_reindexed(tree):
    build(tree)
    f = tree["docs"] / "notes.txt"
    f.write_text("meeting notes about the bicycle", encoding="utf-8")
    os.utime(f, ns=(f.stat().st_atime_ns, f.stat().st_mtime_ns + 10**9))
    counts = build(tree)
    assert counts["updated"] == 1
    assert find(tree, "garden") == []
    assert paths(find(tree, "bicycle")) == ["notes.txt"]


def test_removed_file_leaves_index(tree):
    build(tree)
    (tree["docs"] / "notes.txt").unlink()
    counts = build(tree)
    assert counts["removed"] == 1
    assert find(tree, "garden") == []


def test_new_file_added(tree):
    build(tree)
    (tree["docs"] / "new.txt").write_text("freshword", encoding="utf-8")
    assert build(tree)["indexed"] == 1
    assert paths(find(tree, "freshword")) == ["new.txt"]


def test_unchanged_not_rewritten(tree):
    build(tree)
    assert build(tree)["unchanged"] == 3


def test_file_replaced_by_symlink_leaves_index(tree):
    build(tree)
    f = tree["docs"] / "notes.txt"
    f.unlink()
    f.symlink_to(tree["outside"] / "secret-note.txt")
    build(tree)
    assert find(tree, "garden") == []
    assert find(tree, "zebra") == []


# -- languages -------------------------------------------------------------


def test_ukrainian_case_insensitive(tree):
    build(tree)
    assert paths(find(tree, "ОРЕНДУ")) == ["rent.txt"]


def test_spanish_accents_ignored(tree):
    build(tree)
    assert paths(find(tree, "cancion")) == ["song.md"]
    assert paths(find(tree, "CANCIÓN")) == ["song.md"]


def test_english(tree):
    build(tree)
    assert paths(find(tree, "Garden")) == ["notes.txt"]


def test_ukrainian_morphology_not_handled_exactly(tree):
    """Honest limit: FTS5 unicode61 has no stemmer."""
    build(tree)
    assert find(tree, "документ") == []
    assert find(tree, "оренда") == []


def test_prefix_finds_inflected_forms(tree):
    build(tree)
    assert paths(find(tree, "документ", prefix=True)) == ["rent.txt"]
    assert paths(find(tree, "квартир", prefix=True)) == ["rent.txt"]


def test_all_words_must_match(tree):
    build(tree)
    assert paths(find(tree, "оренду квартири")) == ["rent.txt"]
    assert find(tree, "оренду garden") == []


def test_file_name_is_searched(tree):
    (tree["docs"] / "budget-plan.txt").write_text("nothing here", encoding="utf-8")
    build(tree)
    assert paths(find(tree, "budget")) == ["budget-plan.txt"]


# -- query syntax ----------------------------------------------------------

INJECTIONS = [
    'garden" OR "оренду',
    "garden OR оренду",
    "garden NOT notes",
    "оренду OR garden",
    "garden*",
    "NEAR(garden оренду, 2)",
    '"garden',
    "garden)",
    "body : garden",
    "^garden",
    "garden -notes",
    "(garden OR оренду) AND notes",
]


@pytest.mark.parametrize("query", INJECTIONS)
def test_fts_syntax_is_plain_words(tree, query):
    build(tree)
    try:
        got = find(tree, query)
    except wi.WordIndexError:
        return
    for r in got:
        assert Path(r["path"]).name in {"notes.txt"}


def test_or_does_not_widen(tree):
    build(tree)
    assert paths(find(tree, "garden OR оренду")) == []


def test_star_in_query_is_not_prefix(tree):
    build(tree)
    assert find(tree, "документ*") == []


@pytest.mark.parametrize("query", ["", "   ", '""', "()", "*", "-", "\x00"])
def test_queries_without_words_refused(tree, query):
    build(tree)
    with pytest.raises(wi.WordIndexError):
        find(tree, query)


def test_operator_words_are_searched_as_words(tree):
    build(tree)
    assert find(tree, "OR AND NOT") == []
    (tree["docs"] / "logic.txt").write_text("use AND or OR in the filter", encoding="utf-8")
    build(tree)
    assert paths(find(tree, "OR AND")) == ["logic.txt"]


def test_long_query_refused(tree):
    build(tree)
    with pytest.raises(wi.WordIndexError):
        find(tree, "a" * (wi.MAX_QUERY_CHARS + 1))


def test_search_without_index(tree):
    with pytest.raises(wi.WordIndexError, match="no index"):
        find(tree, "garden")


# -- held-out --------------------------------------------------------------

HELD_OUT = [
    ("звіт за листопад про податки", "податки", True),
    ("звіт за листопад про податки", "листопад", True),
    ("звіт за листопад про податки", "грудень", False),
    ("El informe de la reunión", "reunion", True),
    ("El informe de la reunión", "informe", True),
    ("El informe de la reunión", "factura", False),
    ("Recipe for apple pie", "recipe", True),
    ("Recipe for apple pie", "recipes", False),
    ("Recipe for apple pie", "banana", False),
    ("Київська весна", "київська", True),
    ("Київська весна", "львівська", False),
]


@pytest.mark.parametrize(("text", "query", "hit"), HELD_OUT)
def test_held_out(tree, text, query, hit):
    (tree["docs"] / "held.txt").write_text(text, encoding="utf-8")
    build(tree)
    assert bool(find(tree, query)) is hit


HELD_OUT_SECRET = ["db_password.txt", "aws-credentials.md", "backup.kdbx", ".pgpass", "token.json"]
HELD_OUT_PLAIN = ["passport-photo-list.txt", "tokenize.md", "seedlings.txt", "keynote.txt"]


@pytest.mark.parametrize("name", HELD_OUT_SECRET)
def test_held_out_secret_names(tree, name):
    (tree["docs"] / name).write_text("heldsecret", encoding="utf-8")
    build(tree)
    assert find(tree, "heldsecret") == []


@pytest.mark.parametrize("name", HELD_OUT_PLAIN)
def test_held_out_plain_names(tree, name):
    (tree["docs"] / name).write_text("heldplain", encoding="utf-8")
    build(tree)
    assert name in indexed_paths(tree)


# -- command line ----------------------------------------------------------


def cli(tree, *args, env_on=True):
    env = dict(os.environ, PYTHONPATH=str(SRC))
    if env_on:
        env[wi.ENABLE_ENV] = "1"
    else:
        env.pop(wi.ENABLE_ENV, None)
    return subprocess.run(
        [
            sys.executable,
            "-m",
            "vilna_mcp_files.word_index",
            "--index-dir",
            str(tree["index"]),
            *args,
        ],
        capture_output=True,
        text=True,
        env=env,
        timeout=60,
    )


def test_cli_round_trip(tree):
    r = cli(tree, "index", "--root", str(tree["root"]), "--folder", str(tree["docs"]))
    assert r.returncode == 0, r.stderr
    r = cli(tree, "search", "оренду")
    assert r.returncode == 0
    assert paths(json.loads(r.stdout)["results"]) == ["rent.txt"]
    r = cli(tree, "delete-all")
    assert r.returncode == 0
    assert not tree["index"].exists()


def test_cli_off_exit_2(tree):
    r = cli(tree, "index", "--root", str(tree["root"]), "--folder", str(tree["docs"]), env_on=False)
    assert r.returncode == 2
    assert not tree["index"].exists()


def test_cli_refused_exit_1(tree):
    r = cli(tree, "index", "--root", str(tree["root"]), "--folder", str(tree["outside"]))
    assert r.returncode == 1


def test_cli_usage_exit_2(tree):
    assert cli(tree, "nonsense").returncode == 2
    assert cli(tree).returncode == 2
