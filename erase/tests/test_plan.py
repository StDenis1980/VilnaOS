# SPDX-License-Identifier: GPL-3.0-or-later
from vilna_erase import plan as p


def dev(path, type_="part", fstype="", mounts=(), children=(), uuid=""):
    return {
        "path": path,
        "type": type_,
        "fstype": fstype,
        "uuid": uuid,
        "size": 500_000_000_000,
        "mountpoints": list(mounts) or [None],
        "children": list(children),
    }


def luks(path, inner):
    return dev(path, fstype="crypto_LUKS", children=[inner])


def root(mounts=("/", "/var", "/home")):
    return dev("/dev/mapper/cr_root", "crypt", "btrfs", mounts, uuid="R")


def disk(*parts, path="/dev/nvme0n1"):
    return dev(path, "disk", children=parts)


def plan(*disks):
    return p.make_plan({"blockdevices": list(disks)})


ESP = dev("/dev/nvme0n1p1", fstype="vfat", mounts=["/boot/efi"])


def test_encrypted_system_is_erased_and_windows_and_cards_stay():
    got = plan(
        disk(ESP, luks("/dev/nvme0n1p2", root()), dev("/dev/nvme0n1p3", fstype="ntfs")),
        disk(dev("/dev/sda1", fstype="exfat"), path="/dev/sda"),
    )
    assert not got.blockers
    assert [v.path for v in got.erase] == ["/dev/nvme0n1p2"]
    assert [v.path for v in got.keep] == ["/dev/nvme0n1p3", "/dev/sda1"]


def test_unencrypted_system_is_refused():
    got = plan(disk(ESP, dev("/dev/nvme0n1p2", fstype="btrfs", mounts=["/"])))
    assert got.blockers == (p.NOT_ENCRYPTED,)
    assert not got.erase


def test_unencrypted_home_blocks_an_encrypted_system():
    got = plan(
        disk(
            luks("/dev/nvme0n1p2", root(("/", "/var"))),
            dev("/dev/nvme0n1p3", fstype="ext4", mounts=["/home"]),
        )
    )
    assert got.blockers == (p.NOT_ENCRYPTED,)


def test_separate_encrypted_home_goes_first_and_the_system_last():
    home = dev("/dev/mapper/cr_home", "crypt", "ext4", ["/home"], uuid="H")
    got = plan(disk(luks("/dev/nvme0n1p2", root(("/",))), luks("/dev/nvme0n1p3", home)))
    assert [v.path for v in got.erase] == ["/dev/nvme0n1p3", "/dev/nvme0n1p2"]


def test_second_device_of_the_system_btrfs():
    second = dev("/dev/mapper/cr_two", "crypt", "btrfs", uuid="R")
    got = plan(
        disk(luks("/dev/nvme0n1p2", root())), disk(luks("/dev/sdb1", second), path="/dev/sdb")
    )
    assert {v.path for v in got.erase} == {"/dev/nvme0n1p2", "/dev/sdb1"}
    bare = dev("/dev/sdb1", fstype="btrfs", uuid="R")
    got = plan(disk(luks("/dev/nvme0n1p2", root())), disk(bare, path="/dev/sdb"))
    assert got.blockers == (p.NOT_ENCRYPTED,)


def test_live_system_has_nothing_to_erase():
    got = plan(disk(dev("/dev/sda1", fstype="iso9660", mounts=["/run/overlay"]), path="/dev/sda"))
    assert got.blockers == (p.NO_SYSTEM,)


def volume(mounts=("/",)):
    return dev("/dev/mapper/vg-root", "lvm", "btrfs", mounts, uuid="L")


def test_volume_partly_outside_luks_is_refused():
    pv = dev("/dev/mapper/cr_pv", "crypt", "LVM2_member", children=[volume()])
    bare = dev("/dev/sdb1", fstype="LVM2_member", children=[volume()])
    got = plan(disk(luks("/dev/sda2", pv)), disk(bare, path="/dev/sdb"))
    assert got.blockers == (p.NOT_ENCRYPTED,)
    assert not got.erase


def test_volume_over_two_luks_containers_erases_both():
    one = dev("/dev/mapper/cr_one", "crypt", "LVM2_member", children=[volume()])
    two = dev("/dev/mapper/cr_two", "crypt", "LVM2_member", children=[volume()])
    got = plan(disk(luks("/dev/sda2", one)), disk(luks("/dev/sdb1", two), path="/dev/sdb"))
    assert {v.path for v in got.erase} == {"/dev/sda2", "/dev/sdb1"}


def test_lvm_disk_is_listed_only_while_something_on_it_stays():
    def vdb(*more):
        data = luks("/dev/mapper/vg-data", dev("/dev/mapper/cr_data", "crypt", "ext4", ["/srv"]))
        return disk(dev("/dev/vdb", "disk", "LVM2_member", children=[data, *more]))

    system = disk(ESP, luks("/dev/nvme0n1p2", root()))
    got = plan(system, vdb())
    assert [v.path for v in got.erase] == ["/dev/mapper/vg-data", "/dev/nvme0n1p2"]
    assert got.keep == ()
    got = plan(system, vdb(dev("/dev/mapper/vg-old", "lvm", "ext4")))
    assert [v.path for v in got.keep] == ["/dev/vdb", "/dev/mapper/vg-old"]


def test_memory_cards_and_bare_swap_are_named():
    got = plan(
        disk(ESP, luks("/dev/nvme0n1p2", root()), dev("/dev/nvme0n1p3", fstype="swap")),
        disk(dev("/dev/sda1", fstype="vfat"), path="/dev/sda"),
    )
    assert [v.path for v in got.keep] == ["/dev/nvme0n1p3", "/dev/sda1"]


def test_lsblk_is_asked_for_a_tree():
    # A VM test found it: without this every encrypted system looked unencrypted.
    assert "--tree" in p.LSBLK


def test_swap_with_a_new_key_at_every_start_is_not_listed_as_staying():
    def mapping(path, fstype, mount):
        return dev(path, type_="crypt", fstype=fstype, mounts=[mount])

    plan = p.make_plan(
        {
            "blockdevices": [
                luks("/dev/sda2", mapping("/dev/mapper/cr_root", "btrfs", "/")),
                dev("/dev/sda3", children=[mapping("/dev/mapper/cr_swap", "swap", "[SWAP]")]),
                dev("/dev/sda4", fstype="swap"),
            ]
        }
    )
    assert [v.path for v in plan.keep] == ["/dev/sda4"]
