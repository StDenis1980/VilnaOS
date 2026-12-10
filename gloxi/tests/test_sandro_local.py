# SPDX-License-Identifier: GPL-3.0-or-later
"""Sandro-lite bundled in the Flatpak: folders the person chose, Sandro as a child."""

from __future__ import annotations

import os
import sys
from pathlib import Path

import pytest

from gloxi import sandro_local
from gloxi.sandro_local import (
    LocalSandro,
    SandroStartError,
    add_folder,
    allowed_folders,
    dropped_files,
    ensure_config,
    remove_folder,
    set_dropped_files,
)
from gloxi.tools import FileTools


def load_config(path):
    # Sandro is not installed in the RPM build of Gloxi alone.
    return pytest.importorskip("sandro.config").load_config(path)


def test_folders_round_trip_and_sandro_reads_them(tmp_path):
    cfg = tmp_path / "sandro" / "config.toml"
    ensure_config(cfg)
    assert allowed_folders(cfg) == []
    assert load_config(cfg).allowed_roots == ()  # not Sandro's ~/Documents

    doc = Path('/run/user/1000/doc/ab12cd/Документи "quoted"')
    add_folder(doc, cfg)
    add_folder(doc, cfg)  # twice is once
    add_folder(Path("/run/user/1000/doc/ef34/Music"), cfg)
    assert allowed_folders(cfg) == [doc, Path("/run/user/1000/doc/ef34/Music")]
    assert load_config(cfg).allowed_roots == (doc, Path("/run/user/1000/doc/ef34/Music"))

    remove_folder(doc, cfg)
    assert allowed_folders(cfg) == [Path("/run/user/1000/doc/ef34/Music")]


def test_other_sandro_settings_are_kept(tmp_path):
    cfg = tmp_path / "config.toml"
    cfg.write_text('allowed_roots = []\nkeros_model = "off"\nconfirm_timeout = 60\n')
    add_folder(tmp_path, cfg)
    config = load_config(cfg)
    assert config.keros_model is None and config.confirm_timeout == 60.0
    assert config.allowed_roots == (tmp_path,)


def test_dropped_files_reach_sandro_and_leave_the_folders_alone(tmp_path):
    # Roadmap 1.2, R-3: a dropped file is Sandro read_files, never a folder.
    cfg = tmp_path / "config.toml"
    ensure_config(cfg)
    add_folder(Path("/run/user/1000/doc/ef34/Music"), cfg)
    dropped = Path("/run/user/1000/doc/9a8b/звіт.txt")
    set_dropped_files([dropped, dropped], cfg)
    assert dropped_files(cfg) == [dropped]
    config = load_config(cfg)
    assert config.read_files == (dropped,)
    assert config.allowed_roots == (Path("/run/user/1000/doc/ef34/Music"),)
    set_dropped_files([], cfg)  # a new conversation
    assert dropped_files(cfg) == []
    assert load_config(cfg).read_files == ()
    assert allowed_folders(cfg) == [Path("/run/user/1000/doc/ef34/Music")]


def test_not_in_flatpak_nothing_starts(monkeypatch):
    monkeypatch.delenv("FLATPAK_ID", raising=False)
    monkeypatch.setattr(sandro_local.Path, "exists", lambda self: False)
    assert sandro_local.start_if_needed(True) is None


def test_no_folders_no_tools():
    class Lists:
        def tools(self):
            return [{"tool": "org.vilna.mcp.files", "operations": [{"name": "read"}]}]

        def close(self):
            pass

    tools = FileTools(Lists, (), available=lambda: True)
    assert not tools.available()
    tools.set_roots([Path("/tmp")])
    assert tools.available()


@pytest.fixture
def sandbox(tmp_path):
    runtime = tmp_path / "run"
    runtime.mkdir(mode=0o700)
    env = dict(os.environ)
    env.update(
        XDG_RUNTIME_DIR=str(runtime),
        XDG_CONFIG_HOME=str(tmp_path / "config"),
        XDG_STATE_HOME=str(tmp_path / "state"),
    )
    env.pop("WAYLAND_DISPLAY", None)
    env.pop("DISPLAY", None)
    return env


def test_real_sandro_starts_restarts_and_stops(sandbox, tmp_path):
    pytest.importorskip("sandro")
    cfg = Path(sandbox["XDG_CONFIG_HOME"]) / "sandro" / "config.toml"
    ensure_config(cfg)
    (tmp_path / "docs").mkdir()
    add_folder(tmp_path / "docs", cfg)
    command = [sys.executable, "-m", "sandro", "serve", "--confirm", "deny"]
    sandro = LocalSandro(command, env=sandbox)
    sandro.start()
    try:
        assert sandro_local.alive(sandro.socket)
        # A second Gloxi in the same sandbox uses the running one.
        other = LocalSandro(command, env=sandbox)
        other.start()
        assert not other.running()
        sandro.restart()
        assert sandro.running() and sandro_local.alive(sandro.socket)
    finally:
        sandro.stop()
    assert not sandro_local.alive(sandro.socket)


def test_a_crash_is_reported(sandbox):
    sandro = LocalSandro([sys.executable, "-c", "raise SystemExit(4)"], env=sandbox)
    with pytest.raises(SandroStartError, match="exit 4"):
        sandro.start()


def test_without_a_desktop_sandro_asks_on_gloxis_terminal(sandbox, tmp_path):
    """The chat in a terminal: Sandro runs in its own session and asks on Gloxi's tty."""
    pytest.importorskip("sandro")
    pytest.importorskip("vilna_mcp_files")
    import pty
    import select

    from sandro.client import SandroClient

    cfg = Path(sandbox["XDG_CONFIG_HOME"]) / "sandro" / "config.toml"
    ensure_config(cfg)
    docs = tmp_path / "docs"
    docs.mkdir()
    (docs / "note.txt").write_text("synthetic note\n")
    add_folder(docs, cfg)
    parent, child = pty.openpty()
    # The terminal is Gloxi's stdin, fd 0, as in `flatpak run --command=gloxi`;
    # the child's own fd 0 is /dev/null, so Sandro must get it on another number.
    saved = os.dup(0)
    os.dup2(child, 0)
    try:
        sandro = LocalSandro(env=sandbox, confirm_fd=0)
        sandro.start()
    finally:
        os.dup2(saved, 0)
        os.close(saved)
    try:
        os.write(parent, b"o\n")  # typed ahead: "allow once"
        with SandroClient.connect(sandro.socket) as client:
            result = client.request_action(
                tool="org.vilna.mcp.files",
                operation="read",
                reason="the person asked",
                resources=[(docs / "note.txt").as_uri()],
                arguments={"path": str(docs / "note.txt")},
            )
        shown = b""
        while select.select([parent], [], [], 0.2)[0]:
            shown += os.read(parent, 65536)
        assert result["code"] == "allowed", result
        assert result["result"]["text"] == "synthetic note\n"
        assert "Sandro" in shown.decode(errors="replace")
    finally:
        sandro.stop()
        os.close(parent)
        os.close(child)


def test_the_flatpak_offers_no_backup_talk(monkeypatch):
    """Backups are part of Vilna: the Flatpak has no backup tool to talk about."""
    from gloxi.backup_intro import backup_intro

    monkeypatch.setenv("FLATPAK_ID", "io.github.stdenis1980.Gloxi")
    assert backup_intro(True) is None


def test_the_folders_chosen_before_the_rename_stay(tmp_path):
    old = tmp_path / "herkos"
    old.mkdir()
    (old / "config.toml").write_text('allowed_roots = ["~/Documents"]\n', encoding="utf-8")
    path = sandro_local.config_file({"XDG_CONFIG_HOME": str(tmp_path)})
    assert path == tmp_path / "sandro" / "config.toml"
    assert "Documents" in path.read_text(encoding="utf-8")
    assert not old.exists()


def test_a_folder_sandro_added_on_request_is_listed_and_can_be_taken_back(tmp_path):
    import json

    cfg, granted = tmp_path / "config.toml", tmp_path / "folders.json"
    doc = Path("/home/u/Documents")
    dl = Path("/home/u/Downloads")
    add_folder(doc, cfg)
    granted.write_text(json.dumps({"folders": [str(dl), 5, "relative"]}), encoding="utf-8")
    assert allowed_folders(cfg, granted) == [doc, dl]
    # Stopping to share it removes it from the file Sandro keeps, not from the config.
    assert remove_folder(dl, cfg, granted) == [doc]
    assert json.loads(granted.read_text(encoding="utf-8"))["folders"] == []
    assert allowed_folders(cfg, granted) == [doc]


def test_a_broken_granted_file_adds_nothing(tmp_path):
    granted = tmp_path / "folders.json"
    granted.write_text("{", encoding="utf-8")
    assert allowed_folders(tmp_path / "config.toml", granted) == []
