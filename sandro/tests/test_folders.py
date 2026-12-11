# SPDX-License-Identifier: GPL-3.0-or-later
"""``sandro.allow_folder``: Gloxi asks for one more folder, the person decides."""

from __future__ import annotations

import pytest
from conftest import Env

from sandro.confirm import Answer, Scripted
from sandro.folders import FolderRefused, FolderStore, vet_folder
from sandro.gate import Gate
from sandro.manifest import ManifestRegistry
from sandro.mitos import read_records
from sandro.tools import ToolRegistry


def gate(env: Env, answer: Answer) -> Gate:
    return Gate(
        env.config,
        ManifestRegistry.builtin(),
        ToolRegistry(),
        env.grants,
        env.journal,
        Scripted(answer),
    )


@pytest.fixture
def downloads(env: Env, monkeypatch):
    monkeypatch.setenv("HOME", str(env.home))
    folder = env.home / "Downloads"
    folder.mkdir()
    return folder


def test_a_yes_keeps_the_folder_for_the_next_start(env, downloads):
    g = gate(env, Answer.ONCE)
    answer = g.allow_folder(str(downloads), "tidy up")
    assert answer["code"] == "done" and answer["restart_needed"]
    assert downloads in env.config.all_roots()
    assert FolderStore(env.config.folders_path).folders() == (downloads,)
    kinds = [r["kind"] for _, r in read_records(env.config.journal_path)]
    assert "folder" in kinds


@pytest.mark.parametrize("answer", [Answer.DENY, Answer.FAILED])
def test_a_no_changes_nothing(env, downloads, answer):
    out = gate(env, answer).allow_folder(str(downloads), "tidy up")
    assert out["code"] == "denied_user"
    assert downloads not in env.config.all_roots()


def test_no_answer_is_told_apart_from_a_no(env, downloads):
    out = gate(env, Answer.TIMED_OUT).allow_folder(str(downloads), "tidy up")
    assert out["code"] == "denied_timeout"
    assert downloads not in env.config.all_roots()


def test_the_person_is_asked_in_sandros_words_with_the_folder(env, downloads):
    g = gate(env, Answer.ONCE)
    g.allow_folder(str(downloads), "Downloads to tidy")
    asked = g.confirmer.questions[0]
    assert "Downloads" in asked.summary
    assert asked.reason == "Downloads to tidy"
    assert asked.resources == (downloads.as_uri(),)
    assert asked.choices == (Answer.ONCE,)  # no "for ever without asking" here


def test_a_folder_already_allowed_is_not_asked_about(env):
    inside = env.docs / "sub"
    inside.mkdir()
    g = gate(env, Answer.DENY)
    out = g.allow_folder(str(inside), "x")
    assert out["code"] == "done" and out["already"] and not g.confirmer.questions


def test_a_folder_that_is_never_offered_is_refused_without_asking(env, monkeypatch):
    monkeypatch.setenv("HOME", str(env.home))
    secret = env.home / ".ssh"
    secret.mkdir()
    g = gate(env, Answer.ONCE)
    for bad in (str(env.home), "/", str(secret), str(env.home.parent), "/etc"):
        with pytest.raises(FolderRefused):
            g.allow_folder(bad, "x")
    assert not g.confirmer.questions and not env.config.folders_path.exists()


def test_a_link_into_a_hidden_folder_is_judged_by_where_it_leads(env, tmp_path):
    secret = env.home / ".gnupg"
    secret.mkdir()
    link = env.home / "Innocent"
    link.symlink_to(secret)
    with pytest.raises(FolderRefused):
        vet_folder(str(link), home=env.home)


@pytest.mark.parametrize(
    "raw", ["", "relative/dir", "/tmp/../etc", "a\0b", 5, None, "/no/such/place"]
)
def test_odd_paths_are_refused(env, raw):
    with pytest.raises(FolderRefused):
        vet_folder(raw, home=env.home)


def test_the_documents_portal_folder_is_allowed_other_run_folders_are_not(env, tmp_path):
    # A folder the person picked in a sandbox lives under /run/user/<uid>/doc.
    assert vet_folder(str(env.docs), home=env.home) == env.docs
    with pytest.raises(FolderRefused):
        vet_folder("/run", home=env.home)


def test_sandros_own_state_is_never_offered(env):
    env.config.state_dir.mkdir(parents=True)
    with pytest.raises(FolderRefused):
        vet_folder(str(env.config.state_dir), home=env.home, protected=[env.config.state_dir])


@pytest.mark.parametrize("text", ["{", "[]", '{"folders": "/x"}', "x" * 300_000])
def test_a_broken_store_allows_nothing(tmp_path, text):
    path = tmp_path / "folders.json"
    path.write_text(text, encoding="utf-8")
    store = FolderStore(path)
    assert store.folders() == () and store.load_error


def test_remove_forgets_the_folder(tmp_path):
    store = FolderStore(tmp_path / "folders.json")
    folder = tmp_path / "Downloads"
    store.add(folder)
    assert store.remove(folder) and store.folders() == ()
    assert not store.remove(folder)


def test_a_portal_folder_is_judged_by_where_the_sandbox_sees_it(tmp_path, monkeypatch):
    # In a Flatpak /run/user/<uid>/doc leads to /run/flatpak/doc.
    from sandro import folders

    real = type(tmp_path)("/run/flatpak/doc/3f9a1c/Downloads")
    assert folders._portal_folder(real)
    assert folders._portal_folder(type(tmp_path)("/run/user/1000/doc/3f9a1c/Downloads"))
    assert not folders._portal_folder(type(tmp_path)("/run/flatpak/doc"))
    assert not folders._portal_folder(type(tmp_path)("/run/flatpak/other/x/y"))
    assert not folders._portal_folder(type(tmp_path)("/run/user/1000/bus/x/y/z"))


def test_releasing_a_folder_forgets_it_and_unexports_its_portal_document(
    env, downloads, monkeypatch
):
    import sandro.gate as gate_mod

    calls: list[str] = []
    monkeypatch.setattr(gate_mod, "release_portal", lambda p: calls.append(p) or True)
    g = gate(env, Answer.ONCE)
    g.allow_folder(str(downloads), "tidy up")
    answer = g.release_folder(str(downloads))
    assert answer["forgotten"] and answer["portal_released"]
    assert downloads not in env.config.all_roots()
    assert calls == [str(downloads)]


def test_release_refuses_a_path_that_is_not_absolute(env):
    with pytest.raises(ValueError):
        gate(env, Answer.DENY).release_folder("Downloads")


def test_a_sandbox_portal_path_is_unexported_by_its_host_path(monkeypatch):
    import subprocess

    from sandro.folders import portal_host_path, release_portal

    assert portal_host_path("/run/flatpak/doc/aB3_x-/Downloads", 1000) == (
        "/run/user/1000/doc/aB3_x-/Downloads"
    )
    for odd in ("/home/u/Downloads", "/run/flatpak/doc/a/../b", "/run/flatpak/doc/"):
        assert portal_host_path(odd, 1000) is None
    seen: list[list[str]] = []

    def fake(argv, **kw):
        seen.append(argv)
        return subprocess.CompletedProcess(argv, 0)

    monkeypatch.setattr(subprocess, "run", fake)
    assert not release_portal("/home/u/Downloads") and not seen
    assert release_portal("/run/flatpak/doc/abc/Downloads")
    assert seen[0][:2] == ["flatpak", "document-unexport"]
