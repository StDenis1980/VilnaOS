# SPDX-License-Identifier: GPL-3.0-or-later
from vilna_cloudfolders import plan
from vilna_cloudfolders.settings import Account


def acc(**folders):
    return Account(id="onedrive", folders={k.replace("__", "/"): v for k, v in folders.items()})


def test_no_folder_on_device_means_no_sync_at_all():
    # An empty sync_list makes onedrive sync the whole account: it must never be run so.
    a = acc(Documents="ondemand", Archive="off")
    assert not plan.needs_sync(a)
    assert plan.sync_list(a) == ""


def test_each_folder_lives_in_one_place():
    a = acc(Documents="local", Documents__Big="ondemand", Photos="off", Work="ondemand")
    rules = plan.mount_filters(a)
    listed = [line for line in plan.sync_list(a).splitlines() if not line.startswith("#")]
    # Kept on the device: in sync_list, hidden from the mount.
    assert "/Documents/" in listed and "- /Documents/**" in rules
    # On demand inside a kept folder: excluded from sync, shown by the mount, and its
    # rule comes before the parent's so rclone sees it first.
    assert "!/Documents/Big/" in listed
    assert rules.index("+ /Documents/Big/**") < rules.index("- /Documents/**")
    # Not synced: in neither.
    assert "- /Photos/**" in rules and not any("Photos" in line for line in listed)
    # Exclusions come before the folders kept.
    assert listed.index("!/Documents/Big/") < listed.index("/Documents/")


def test_unlisted_folder_takes_the_nearest_parent_mode():
    a = acc(Documents="local", Documents__Old="off")
    assert a.mode_of("Documents/Old/2019") == "off"
    assert a.mode_of("Documents/New") == "local"
    assert a.mode_of("Music") == "ondemand"
    assert plan.where(a, "Documents/Old") is None
    assert plan.where(a, "Music").startswith(str(a.mount_path()))


def test_build_folders_are_skipped_only_when_chosen():
    a = acc(Code="local")
    assert "node_modules" in plan.onedrive_config(a)
    a.skip_build_dirs = False
    assert "skip_dir" not in plan.onedrive_config(a)


def test_mount_uses_the_cache_limit_and_our_own_config():
    a = acc()
    a.cache_limit_gb = 12
    cmd = plan.mount_command(a)
    assert cmd[cmd.index("--vfs-cache-max-size") + 1] == "12G"
    assert "vilna-cloud-folders" in cmd[cmd.index("--config") + 1]
