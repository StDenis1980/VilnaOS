# SPDX-License-Identifier: GPL-3.0-or-later
"""What leaves Gloxi (the public form, the model) has no password, card or home folder."""

from __future__ import annotations

import json
import os
import stat
import tomllib
from pathlib import Path
from urllib.parse import unquote

from gloxi import crash
from gloxi.feedback import FeedbackTalk
from gloxi.herkos_local import add_folder, allowed_folders
from gloxi.tools import OPERATIONS, _from_answer

PASSWORD = "FakePassw0rd!"
CARD = "4111 1111 1111 1111"
HOME = "/home/testuser"


def test_the_crash_report_and_the_computer_lines_are_hidden_too():
    report = crash.Crash(Path("/x"), 0, f"boom\npassword: {PASSWORD}\nhome={HOME}/.config\n")
    lines = [f"password: {PASSWORD}", f"card {CARD}", f"Folder: {HOME}/Documents"]
    t = FeedbackTalk(system_lines=lambda: list(lines), latest_crash=lambda: report)
    t.start(f"It failed opening {HOME}/Documents/notes.txt")
    if t.step == "expected":
        t.answer("")
    t.answer("1")  # add the computer
    t.answer("1")  # add the crash report
    assert t.step == "confirm"
    t.answer("1")
    for text in (unquote(t.url), t.draft.crash, "\n".join(t.draft.system), t.draft.what):
        assert PASSWORD not in text
        assert CARD not in text
        assert HOME not in text


def test_a_link_is_never_read_as_a_crash_report(tmp_path: Path):
    secret = tmp_path / "secret.txt"
    secret.write_text(f"password: {PASSWORD}", encoding="utf-8")
    folder = tmp_path / "crashes"
    folder.mkdir()
    (folder / "crash-29991231-235959.txt").symlink_to(secret)
    assert crash.latest(folder, now=secret.stat().st_mtime) is None


def test_crash_reports_and_the_folder_list_are_private_files(tmp_path: Path):
    old = os.umask(0o022)
    try:
        path = crash.save("Gloxi crashed\n", tmp_path / "crashes")
        config = tmp_path / "herkos" / "config.toml"
        add_folder(tmp_path / "docs", config)
    finally:
        os.umask(old)
    assert path is not None
    assert stat.S_IMODE(path.stat().st_mode) & 0o077 == 0
    assert stat.S_IMODE(config.stat().st_mode) & 0o077 == 0


def test_a_line_break_in_a_folder_name_does_not_add_a_setting(tmp_path: Path):
    config = tmp_path / "config.toml"
    evil = tmp_path / 'x"\nkeros_model = "off"\nallowed_roots = ["/"]\n#'
    add_folder(evil, config)
    data = tomllib.loads(config.read_text(encoding="utf-8"))
    assert data == {"allowed_roots": [str(evil)]}
    config.write_text("not = [toml", encoding="utf-8")
    add_folder(tmp_path / "docs", config)
    assert allowed_folders(config) == [tmp_path / "docs"]


def test_a_denial_reaches_the_model_without_a_password_or_a_home_folder():
    answer = {
        "decision": "denied",
        "code": "denied_user",
        "message": f"password: {PASSWORD} path={HOME}/x",
    }
    outcome = _from_answer(OPERATIONS["read"], None, answer)
    payload = json.loads(outcome.for_model)
    assert PASSWORD not in payload["message"]
    assert HOME not in payload["message"]
