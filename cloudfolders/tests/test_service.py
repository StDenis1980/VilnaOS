# SPDX-License-Identifier: GPL-3.0-or-later
import pytest

from vilna_cloudfolders.service import RESYNC_MARK, CloudError, CloudFolders, Result


def test_keeping_a_folder_on_device_starts_sync(cf, runner):
    out = cf.set_mode("Documents", "local")
    assert out["changed"] and out["mode"] == "local"
    assert runner.ran("restart", "vilna-cloud-sync@onedrive.service")
    account = cf.load().get(None)
    assert "/Documents/" in (account.confdir() / "sync_list").read_text()


def test_removing_the_copy_needs_confirmation(cf, runner):
    cf.set_mode("Documents", "local")
    runner.calls.clear()
    with pytest.raises(CloudError, match="confirm"):
        cf.set_mode("Documents", "ondemand")
    assert cf.load().get(None).folders["Documents"] == "local"
    assert not runner.ran("gio", "trash")


def test_stopping_sync_needs_confirmation(cf):
    with pytest.raises(CloudError, match="confirm"):
        cf.set_mode("Photos", "off")


def test_copy_goes_to_trash_only_after_upload(cf, runner, home):
    cf.set_mode("Documents", "local")
    local = cf.load().get(None).sync_path() / "Documents"
    local.mkdir(parents=True)
    runner.calls.clear()
    out = cf.set_mode("Documents", "ondemand", confirmed=True)
    upload = next(i for i, c in enumerate(runner.calls) if "--upload-only" in c)
    trash = next(i for i, c in enumerate(runner.calls) if c[:2] == ["gio", "trash"])
    assert upload < trash
    assert out["local_copy_moved_to_trash"] == str(local)


def test_failed_upload_changes_nothing(cf, runner):
    cf.set_mode("Documents", "local")
    runner.answers["--upload-only"] = Result(1, "", "network is down")
    with pytest.raises(CloudError, match="nothing was changed"):
        cf.set_mode("Documents", "off", confirmed=True)
    assert cf.load().get(None).folders["Documents"] == "local"
    assert not runner.ran("gio", "trash")


def test_last_folder_off_device_stops_sync(cf, runner):
    cf.set_mode("Documents", "local")
    runner.calls.clear()
    cf.set_mode("Documents", "ondemand", confirmed=True)
    assert runner.ran("stop", "vilna-cloud-sync@onedrive.service")
    assert not runner.ran("restart", "vilna-cloud-sync@onedrive.service")


def test_changed_folder_list_asks_onedrive_to_recheck(cf):
    cf.set_mode("A", "local")
    cf.set_mode("B", "local")
    account = cf.load().get(None)
    assert (account.confdir() / RESYNC_MARK).exists()
    calls = []
    cf.run_sync("onedrive", call=lambda c: calls.append(c) or 0, sleep=lambda _s: None, passes=2)
    first, second = calls[:2], calls[2:]
    assert all("--resync" in c for c in first)
    # Only once, after a pass that went through.
    assert second and not any("--resync" in c for c in second)


def test_each_kept_folder_is_synced_on_its_own(cf):
    cf.set_mode("Documents", "local")
    cf.set_mode("Documents/Work", "local")  # inside a kept folder: no pass of its own
    cf.set_mode("Photos", "ondemand")
    cf.set_mode("Photos/2026", "local")
    dirs = [c[c.index("--single-directory") + 1] for c in cf.sync_passes("onedrive")]
    assert sorted(dirs) == ["Documents", "Photos/2026"]
    assert all("--monitor" not in c for c in cf.sync_passes("onedrive"))


def test_a_failed_folder_keeps_the_recheck_and_is_logged(cf, capsys):
    cf.set_mode("A", "local")
    cf.set_mode("B", "local")
    cf.run_sync("onedrive", call=lambda c: 1, sleep=lambda _s: None, passes=1)
    assert (cf.load().get(None).confdir() / RESYNC_MARK).exists()
    out = capsys.readouterr().out
    assert out.startswith("<4>") and "A" in out


def test_pause_stops_everything(cf, runner):
    cf.set_mode("A", "local")
    runner.calls.clear()
    cf.set_paused(True)
    assert runner.ran("stop", "vilna-cloud-sync@onedrive.service")
    assert runner.ran("stop", "vilna-cloud-mount@onedrive.service")
    assert cf.status()["accounts"][0]["state"] == "paused"


@pytest.mark.parametrize("gb", [0, -1, 1.5, True, "10", 10**6])
def test_bad_cache_limits_are_refused(cf, gb):
    with pytest.raises(CloudError):
        cf.set_cache_limit(gb)


def test_syncing_build_folders_needs_confirmation(cf):
    with pytest.raises(CloudError, match="confirm"):
        cf.set_skip_build_dirs(False)
    assert cf.set_skip_build_dirs(False, confirmed=True)["skip_build_dirs"] is False


def test_status_shows_errors_and_never_the_token(cf, runner):
    account = cf.load().get(None)
    account.confdir().mkdir(parents=True, exist_ok=True)
    (account.confdir() / "refresh_token").write_text("SECRET-TOKEN")
    runner.answers["journalctl"] = Result(0, "Authentication failed\n")
    out = cf.status()
    assert "SECRET-TOKEN" not in repr(out)
    assert out["accounts"][0]["signed_in"]["sync"] is True
    assert out["accounts"][0]["state"] == "error"


def test_folder_list_reads_the_cloud_and_skips_odd_names(cf, runner):
    runner.answers["lsjson"] = Result(
        0, '[{"Name": "Documents"}, {"Name": "x*y"}, {"Name": ".."}, 5]'
    )
    rows = cf.list_folders()["folders"]
    assert [r["folder"] for r in rows] == ["Documents"]
    assert rows[0]["mode"] == "ondemand"


def test_cloud_unreachable_still_lists_own_choices(cf, runner):
    cf.set_mode("Work", "local")
    runner.answers["lsjson"] = Result(1, "", "couldn't connect")
    out = cf.list_folders()
    assert [r["folder"] for r in out["folders"]] == ["Work"]
    assert "could not read" in out["note"]


def _other_client(home, sync_dir_line):
    conf = home / ".config" / "onedrive"
    conf.mkdir(parents=True, exist_ok=True)
    (conf / "config").write_text(sync_dir_line, encoding="utf-8")
    return conf / "config"


def test_refuses_the_folder_another_onedrive_client_syncs(cf, home, runner):
    _other_client(home, "# no sync_dir: the client uses ~/OneDrive\n")
    with pytest.raises(CloudError, match="another onedrive client"):
        cf.set_mode("Documents", "local")
    assert cf.load().get(None).mode_of("Documents") != "local"
    assert not runner.ran("restart", "vilna-cloud-sync@onedrive.service")


def test_a_client_in_another_folder_is_no_clash(cf, home, runner):
    _other_client(home, 'sync_dir = "~/OneDrive-old"\n')
    out = cf.set_mode("Documents", "local")
    assert out["mode"] == "local"
    assert runner.ran("restart", "vilna-cloud-sync@onedrive.service")


def test_sync_service_does_not_start_into_a_folder_in_use(cf, home):
    cf.set_mode("Documents", "local")
    _other_client(home, f"sync_dir = '{home}/OneDrive'\n")
    with pytest.raises(CloudError, match="another onedrive client"):
        cf.sync_passes("onedrive")


def test_first_sync_is_not_reported_as_up_to_date(cf, runner):
    cf.set_mode("Documents", "local")
    runner.answers["is-active"] = Result(0)
    runner.answers["ActiveEnterTimestamp"] = Result(0, "@1700000000\n")
    runner.answers["--since @1700000000"] = Result(0, "Starting a sync with Microsoft OneDrive\n")
    assert cf.status()["accounts"][0]["state"] == "syncing"
    runner.answers["--since @1700000000"] = Result(
        0, "Starting a sync\nSync with Microsoft OneDrive is complete\n"
    )
    assert cf.status()["accounts"][0]["state"] == "ok"


def test_removed_account_takes_its_sign_ins_along(cf):
    account = cf.load().get(None)
    account.confdir().mkdir(parents=True, exist_ok=True)
    (account.confdir() / "refresh_token").write_text("x")
    cf.remove_account(account.id)
    cf.add_account("onedrive")
    assert CloudFolders.signed_in(cf.load().get("onedrive")) == {"sync": False, "on_demand": False}


def test_failures_from_before_the_sign_in_are_not_shown(cf, runner):
    runner.answers["journalctl"] = Result(0, "vilna-cloud-mount@onedrive.service: Failed\n")
    assert cf.status()["accounts"][0]["errors"] == []
    assert cf.status()["accounts"][0]["state"] != "error"


def _emblems(runner):
    return [(c[4], c[6]) for c in runner.calls if c[:2] == ["gio", "set"]]


def test_files_shows_syncing_then_the_state_of_each_kept_folder(cf, runner):
    cf.set_mode("A", "local")
    cf.set_mode("B", "local")
    account = cf.load().get(None)
    for name in ("A", "B"):
        (account.sync_path() / name).mkdir(parents=True)
    runner.calls.clear()
    fail_b = lambda c: 1 if c[-1] == "B" else 0  # noqa: E731
    cf.run_sync("onedrive", call=fail_b, sleep=lambda _s: None, passes=2)
    marks = _emblems(runner)
    a, b, top = (
        str(account.sync_path() / "A"),
        str(account.sync_path() / "B"),
        str(account.sync_path()),
    )
    assert marks.index((a, "vilna-cloud-syncing")) < marks.index((a, "vilna-cloud-local"))
    assert (b, "vilna-cloud-error") in marks
    assert marks[-1] == (top, "vilna-cloud-error")
    # The second pass changed nothing, so Files is not touched again.
    assert len(marks) == len(set(marks))


def test_a_missing_gio_never_stops_the_sync(cf, runner):
    cf.set_mode("A", "local")
    (cf.load().get(None).sync_path() / "A").mkdir(parents=True)

    def no_gio(cmd, timeout):
        if cmd[0] == "gio":
            raise FileNotFoundError("gio")
        return runner(cmd, timeout)

    cf.run = no_gio
    cf.run_sync("onedrive", call=lambda c: 0, sleep=lambda _s: None, passes=1)
    assert not (cf.load().get(None).confdir() / "resync-needed").exists()
