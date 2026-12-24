# SPDX-License-Identifier: GPL-3.0-or-later
"""End to end with the real restic program (skipped where it is not installed)."""

from __future__ import annotations

import json
import shutil

import pytest
from conftest import needs_restic

from vilna_backup import keys, service
from vilna_backup.service import Backup, BackupError
from vilna_backup.settings import parse_destination

pytestmark = needs_restic


def test_nothing_runs_before_the_recovery_sheet_is_confirmed(backup, tmp_path):
    backup.set_up(parse_destination(str(tmp_path / "usb")))
    assert not backup.settings.enabled
    with pytest.raises(BackupError, match="recovery sheet"):
        backup.run()
    with pytest.raises(BackupError, match="recovery sheet"):
        backup.start()
    rec = backup.run(scheduled=True)  # a timer firing early only logs
    assert rec["ok"] is False


def test_only_the_recovery_key_confirms(backup, tmp_path):
    recovery = backup.set_up(parse_destination(str(tmp_path / "usb")))
    with pytest.raises(BackupError):
        backup.confirm_recovery(keys.new_recovery_key())
    password = backup.store.get(backup.settings.repo_id, keys.REPO_PASSWORD)
    with pytest.raises(BackupError):
        backup.confirm_recovery(password)  # the device key is not the sheet
    s = backup.confirm_recovery(recovery.lower())
    assert s.enabled and s.recovery_confirmed
    assert s.device_key_id and s.recovery_key_id and s.device_key_id != s.recovery_key_id


def test_password_lives_in_the_key_store_only(ready, tmp_path):
    backup, recovery = ready
    password = backup.store.get(backup.settings.repo_id, keys.REPO_PASSWORD)
    assert password
    text = backup.settings_file.read_text()
    assert password not in text and recovery not in text
    for f in (tmp_path / "usb").rglob("*"):
        if f.is_file():
            data = f.read_bytes()
            assert password.encode() not in data and recovery.encode() not in data


def test_set_up_twice_is_refused(ready, tmp_path):
    backup, _ = ready
    with pytest.raises(BackupError, match="R4"):
        backup.set_up(parse_destination(str(tmp_path / "other")))


def test_existing_backups_need_recover(backup, tmp_path):
    first = Backup(**{**backup.__dict__, "settings_file": tmp_path / "other.json"})
    first.set_up(parse_destination(str(tmp_path / "usb")))
    with pytest.raises(BackupError, match="recover"):
        backup.set_up(parse_destination(str(tmp_path / "usb")))


def test_backup_and_restore_into_a_new_folder(ready, layout):
    backup, _ = ready
    rec = backup.run()
    assert rec["ok"] and rec["snapshot"]
    assert backup.status()["last_backup"]["snapshot"] == rec["snapshot"]
    snaps = backup.snapshots()
    assert len(snaps) == 1 and "vilna" in snaps[0]["tags"]

    target = layout.home / "Documents" / "Відновлено"
    out = backup.restore_to_new_folder(str(target))
    assert out["files"] > 0
    assert (target / "Documents" / "zvit.txt").read_text() == "звіт"
    assert (target / "Passwords.kdbx").exists()
    assert (target / ".config" / "dconf" / "user").exists()
    # Left out by the preset and the rules:
    assert not (target / "Videos").exists()
    assert not (target / "Downloads").exists()
    assert not (target / ".ssh").exists()
    assert not (target / ".local/share/gloxi/history").exists()
    assert not (target / "Documents/models/qwen.gguf").exists()
    assert not (target / ".var/app/org.gnome.Maps/cache").exists()


def test_restore_one_file(ready, layout):
    backup, _ = ready
    backup.run()
    target = layout.home / "Documents" / "one"
    backup.restore_to_new_folder(str(target), path="Documents/zvit.txt")
    files = [p for p in target.rglob("*") if p.is_file()]
    assert files == [target / "Documents" / "zvit.txt"]


def test_restore_never_overwrites(ready, layout):
    backup, _ = ready
    backup.run()
    with pytest.raises(BackupError, match="not empty"):
        backup.restore_to_new_folder(str(layout.home / "Documents"))
    with pytest.raises(BackupError, match="inside the home"):
        backup.restore_to_new_folder("/tmp/elsewhere")
    with pytest.raises(BackupError):
        backup.restore_to_new_folder(str(layout.home / "x"), path="../../etc")


def test_restore_in_place_asks_with_the_list(ready, layout):
    backup, _ = ready
    backup.run()
    zvit = layout.home / "Documents" / "zvit.txt"
    zvit.write_text("зіпсовано")
    (layout.home / "Pictures" / "2024" / "b.jpg").unlink()
    seen = {}

    def no(replaced, new):
        seen.update(replaced=replaced, new=new)
        return False

    assert backup.restore_in_place(confirm=no)["restored"] is False
    assert seen["replaced"] == [str(zvit)]
    assert seen["new"] == 1  # b.jpg; folders that are here already do not count
    assert zvit.read_text() == "зіпсовано"

    out = backup.restore_in_place(confirm=lambda r, n: True)
    assert out["restored"] and out["replaced"] == 1
    assert zvit.read_text() == "звіт"
    assert (layout.home / "Pictures" / "2024" / "b.jpg").exists()


def test_restore_in_place_keeps_this_devices_keys(ready, layout):
    backup, _ = ready
    backup.set_paths(system_secrets=True, by_assistant=False)
    backup.run()
    keyring = layout.home / ".local/share/keyrings/login.keyring"
    keyring.write_text("this device")
    (layout.home / ".local/share/keyrings/work.keyring").unlink(missing_ok=True)
    backup.set_schedule("weekly")  # the settings change after the backup

    preview = backup.preview_in_place()
    assert str(keyring) not in preview["replaced"]
    assert str(backup.settings_file) not in preview["replaced"]
    out = backup.restore_in_place(confirm=lambda r, n: True)

    assert keyring.read_text() == "this device"
    restored = [p for p in keyring.parent.iterdir() if p.name.startswith("login-restored-")]
    assert len(restored) == 1 and restored[0].read_text() == "secret"
    assert out["keyrings"] == [restored[0].name]
    assert oct(restored[0].stat().st_mode & 0o777) == "0o600"
    assert backup.settings.schedule == "weekly"
    assert not (backup.state / "restore-keyrings").exists()
    # A second restore does not pile up copies.
    assert backup.restore_in_place(confirm=lambda r, n: True)["keyrings"] == []


def test_restore_in_place_rechecks_the_list(ready, layout):
    backup, _ = ready
    backup.run()
    zvit = layout.home / "Documents" / "zvit.txt"
    zvit.write_text("змінено")
    shown = backup.preview_in_place()["replaced"]
    assert shown == [str(zvit)]
    (layout.home / ".config/gloxi/config.toml").write_text("changed meanwhile")
    # The window confirms only the files it showed: more would be replaced now.
    out = backup.restore_in_place(confirm=lambda replaced, new: set(replaced) <= set(shown))
    assert out["restored"] is False
    assert zvit.read_text() == "змінено"


def test_turn_on_after_recover(ready, tmp_path, layout, systemd):
    old, recovery = ready
    old.run()
    new = Backup(
        layout=layout,
        store=keys.FileStore(tmp_path / "new-keys"),
        settings_file=tmp_path / "new-settings.json",
        state=tmp_path / "new-state",
        run_cmd=systemd,
    )
    with pytest.raises(BackupError, match="no place"):
        new.turn_on()
    new.recover(old.settings.destination, recovery)
    assert new.turn_on().enabled
    assert new.run()["ok"]


def test_limit_is_respected(ready):
    backup, _ = ready
    backup.set_paths(limit_bytes=100)
    with pytest.raises(BackupError, match="does not fit"):
        backup.run()
    assert backup.status()["last_backup"]["ok"] is False


def test_new_device_with_the_recovery_key(ready, tmp_path, layout, systemd):
    old, recovery = ready
    old.run()
    new = Backup(
        layout=layout,
        store=keys.FileStore(tmp_path / "new-keys"),
        settings_file=tmp_path / "new-settings.json",
        state=tmp_path / "new-state",
        run_cmd=systemd,
    )
    with pytest.raises(BackupError):
        new.recover(old.settings.destination, keys.new_recovery_key())
    s = new.recover(old.settings.destination, recovery)
    assert s.recovery_confirmed and not s.enabled
    assert s.recovery_key_id == old.settings.recovery_key_id
    assert s.device_key_id not in (old.settings.device_key_id, s.recovery_key_id)
    assert len(new.snapshots()) == 1


def test_check(ready):
    backup, _ = ready
    backup.run()
    rec = backup.check(auto=True)
    assert rec["ok"] and rec["read_data"]  # first check reads data back
    rec = backup.check(auto=True)
    assert rec["ok"] and not rec["read_data"]  # then only once a month


def test_assistant_limits(ready, layout):
    backup, _ = ready
    with pytest.raises(BackupError, match="secrets"):
        backup.set_paths(add=[str(layout.home / ".ssh")])
    with pytest.raises(BackupError, match="secrets"):
        backup.set_paths(system_secrets=True)
    with pytest.raises(BackupError, match="outside"):
        backup.set_paths(add=["/etc"])
    s = backup.set_paths(
        add=[str(layout.home / "Videos")], remove=[str(layout.home / "Pictures/2019")]
    )
    assert s.include == (str(layout.home / "Videos"),)
    assert s.exclude == (str(layout.home / "Pictures/2019"),)
    s = backup.set_paths(system_secrets=True, by_assistant=False)
    assert s.system_secrets


def test_schedule_follows_enabled(ready, systemd):
    backup, _ = ready
    out = backup.set_schedule("hourly")
    assert out["schedule"] == "hourly" and out["note"] == "timer on: hourly"
    with pytest.raises(BackupError):
        backup.set_schedule("every minute")


def test_start_uses_systemd(ready, systemd):
    backup, _ = ready
    assert backup.start() == {"started": True, "via": "systemd"}
    assert ["systemctl", "--user", "start", "--no-block", "vilna-backup.service"] in systemd.calls


def test_run_log_keeps_no_paths(ready):
    backup, _ = ready
    backup.run()
    log = (backup.state / "runs.jsonl").read_text()
    rec = json.loads(log.splitlines()[-1])
    assert set(rec) >= {"time", "kind", "ok", "snapshot"}
    assert "zvit" not in log


def test_set_up_keeps_the_choices_from_the_dialog(backup, tmp_path, layout):
    backup.set_paths(
        preset="settings", add=[str(layout.home / "Videos")], gloxi_history=True, limit_bytes=10**9
    )
    backup.set_schedule("weekly")
    backup.set_up(parse_destination(str(tmp_path / "usb")))
    s = backup.settings
    assert s.preset == "settings" and s.include == (str(layout.home / "Videos"),)
    assert s.gloxi_history and s.limit_bytes == 10**9 and s.schedule == "weekly"
    assert not s.enabled


def test_restore_in_place_leaves_what_changed_after_the_person_saw_the_list(ready, layout):
    backup, _ = ready
    backup.run()
    zvit = layout.home / "Documents" / "zvit.txt"
    zvit.write_text("змінено")
    shown = backup.preview_in_place()
    zvit.write_text("написано, поки людина читала список")
    out = backup.restore_in_place(confirm=lambda r, n: True, shown=shown)
    assert zvit.read_text() == "написано, поки людина читала список"
    assert out["left"] == [str(zvit)]
    assert out["replaced"] == 0


def test_restore_in_place_names_what_a_link_keeps_out(ready, layout, tmp_path):
    backup, _ = ready
    backup.run()
    elsewhere = tmp_path / "elsewhere"
    shutil.move(layout.home / "Pictures", elsewhere)
    (layout.home / "Pictures").symlink_to(elsewhere)
    (elsewhere / "2024" / "b.jpg").unlink()
    out = backup.restore_in_place(confirm=lambda r, n: True)
    assert not (elsewhere / "2024" / "b.jpg").exists()
    assert str(layout.home / "Pictures" / "2024" / "b.jpg") in out["left"]
    assert (layout.home / "Pictures").is_symlink()


@pytest.mark.parametrize("many", [1000, 0], ids=["by name", "everything"])
def test_restore_in_place_brings_back_odd_names(ready, layout, monkeypatch, many):
    # Past MAX_INCLUDES everything is restored beside; both ways place the same files.
    monkeypatch.setattr(service, "MAX_INCLUDES", many)
    backup, _ = ready
    folder = layout.home / "Documents" / "$HOME [1]"
    (folder / "empty").mkdir(parents=True)
    names = ["a*?", "line\nbreak", "space ", "#hash"]
    for name in names:
        (folder / name).write_text(name)
    (layout.home / "Documents" / "kept.txt").write_text("kept")
    backup.run()
    for name in names[:2]:
        (folder / name).write_text("changed")
    for name in names[2:]:
        (folder / name).unlink()
    (folder / "empty").rmdir()
    (layout.home / "Documents" / "kept.txt").write_text("kept, then changed")
    out = backup.restore_in_place(confirm=lambda r, n: True)
    assert [(folder / n).read_text() for n in names] == names
    assert (folder / "empty").is_dir()
    assert (layout.home / "Documents" / "kept.txt").read_text() == "kept"
    assert out["left"] == []
    assert not list(layout.home.rglob(".vilna-restore-*"))
    assert not (backup.state / "restore-staging").exists()


def test_restore_in_place_names_files_that_are_folders_now(ready, layout):
    backup, _ = ready
    documents = layout.home / "Documents"
    (documents / "plan").write_text("plan")
    (documents / "blank").write_text("")
    (documents / "drawer").mkdir()
    backup.run()
    for name in ("plan", "blank"):
        (documents / name).unlink()
        (documents / name).mkdir()
    out = backup.restore_in_place(confirm=lambda r, n: True)
    # The empty folder that is still a folder is not reported.
    assert out["left"] == [str(documents / "blank"), str(documents / "plan")]
    assert (documents / "plan").is_dir()
