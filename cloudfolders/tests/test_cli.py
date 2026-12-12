# SPDX-License-Identifier: GPL-3.0-or-later
import json

from vilna_cloudfolders.cli import main


def test_json_r3_without_yes_is_refused(cf, capsys):
    main(["--json", "mode", "Docs", "local"], cf)
    capsys.readouterr()
    assert main(["--json", "mode", "Docs", "ondemand"], cf) == 1
    assert "not confirmed" in json.loads(capsys.readouterr().out)["error"]
    assert main(["--json", "mode", "Docs", "ondemand", "--yes"], cf) == 0


def test_sign_in_is_not_for_json(cf, capsys):
    assert main(["--json", "sign-in"], cf) == 1
    assert "person" in json.loads(capsys.readouterr().out)["error"]


def test_bad_folder_is_a_json_error(cf, capsys):
    assert main(["--json", "mode", "../x", "local"], cf) == 1
    assert "error" in json.loads(capsys.readouterr().out)


def test_json_may_come_after_the_command(cf, capsys):
    assert main(["status", "--json"], cf) == 0
    assert json.loads(capsys.readouterr().out)["accounts"]
