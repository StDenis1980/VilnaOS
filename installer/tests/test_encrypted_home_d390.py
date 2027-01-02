# SPDX-License-Identifier: GPL-3.0-or-later
"""Finding the encrypted home partition in recorded data (#1194, D390).

All disks, labels and identifiers are invented. The tests read only their own
temporary files and run no programs.
"""

from __future__ import annotations

import ast
import copy
import json
import os
from pathlib import Path
from typing import Any

import pytest

from vilna_installer import encrypted_home as eh

MiB = 1 << 20
GiB = 1 << 30
ROOT_LUKS = "11111111-1111-4111-8111-111111111111"
HOME_LUKS = "22222222-2222-4222-8222-222222222222"
HOME_FS = "33333333-3333-4333-8333-333333333333"
LUKS2 = f"""LUKS header information
Version:        2
Epoch:          3
Metadata area:  16384 [bytes]
Keyslots area:  16744448 [bytes]
UUID:           {HOME_LUKS}
Label:          (no label)
Subsystem:      (no subsystem)
Flags:          (no flags)

Data segments:
  0: crypt
        offset: 16777216 [bytes]
        length: (whole device)
        cipher: aes-xts-plain64
        sector: 512 [bytes]

Keyslots:
  0: luks2
        Key:        512 bits
        Priority:   normal
        Cipher:     aes-xts-plain64
        Cipher key: 512 bits
        PBKDF:      argon2id
        Salt:       01 02 03 04
        Digest ID:  0
Tokens:
Digests:
  0: pbkdf2
        Hash:       sha256
        Iterations: 1000
"""
LUKS1 = f"""LUKS header information for /dev/vda3
Version:        1
Cipher name:    aes
Cipher mode:    xts-plain64
Hash spec:      sha256
Payload offset: 4096
MK bits:        512
MK digest:      01 02 03 04
UUID:           {HOME_LUKS}

Key Slot 0: ENABLED
        Iterations:             1000
        Salt:                   01 02 03 04
        Key material offset:    8
        AF stripes:             4000
Key Slot 1: DISABLED
Key Slot 2: DISABLED
"""


@pytest.fixture(autouse=True)
def _no_programs(monkeypatch: pytest.MonkeyPatch) -> None:
    import subprocess

    def refuse(*args: Any, **kwargs: Any) -> Any:
        raise AssertionError("these tests must not start programs")

    monkeypatch.setattr(subprocess, "Popen", refuse)
    monkeypatch.setattr(os, "system", refuse)
    monkeypatch.delenv(eh.ENABLE_ENV, raising=False)


def layout() -> dict[str, Any]:
    return {
        "blockdevices": [
            {
                "name": "vda",
                "type": "disk",
                "size": 512 * GiB,
                "ro": False,
                "children": [
                    {
                        "name": "vda1",
                        "type": "part",
                        "size": 512 * MiB,
                        "start": 2048,
                        "fstype": "vfat",
                        "partlabel": "ESP",
                        "mountpoints": [None],
                    },
                    {
                        "name": "vda2",
                        "type": "part",
                        "size": 64 * GiB,
                        "start": 2048 + 1024 * 1024,
                        "fstype": "crypto_LUKS",
                        "uuid": ROOT_LUKS,
                        "partuuid": "aaaaaaaa-0000-4000-8000-000000000002",
                        "children": [
                            {
                                "name": "cr_root",
                                "type": "crypt",
                                "size": 64 * GiB - 16 * MiB,
                                "fstype": "btrfs",
                                "uuid": "44444444-4444-4444-8444-444444444444",
                                "mountpoints": ["/mnt"],
                            }
                        ],
                    },
                    {
                        "name": "vda3",
                        "type": "part",
                        "size": 128 * GiB,
                        "start": 2048 + 130 * 1024 * 1024,
                        "fstype": "crypto_LUKS",
                        "fsver": "2",
                        "uuid": HOME_LUKS,
                        "partuuid": "aaaaaaaa-0000-4000-8000-000000000003",
                        "partlabel": "vilna-home",
                        "children": [
                            {
                                "name": "opened",
                                "type": "crypt",
                                "size": 128 * GiB - 16 * MiB,
                                "fstype": "btrfs",
                                "label": "home",
                                "uuid": HOME_FS,
                                "mountpoints": ["/home"],
                            }
                        ],
                    },
                ],
            }
        ]
    }


class Data:
    def __init__(self) -> None:
        self.tree = layout()
        self.dumps: dict[str, str] = {"/dev/vda3": LUKS2}
        self.options: dict[str, Any] = {"target_root": "/dev/vda2", "enable": True}

    @property
    def disk(self) -> dict[str, Any]:
        return self.tree["blockdevices"][0]

    @property
    def root(self) -> dict[str, Any]:
        return self.disk["children"][1]

    @property
    def home(self) -> dict[str, Any]:
        return self.disk["children"][2]

    @property
    def inner(self) -> dict[str, Any]:
        return self.home["children"][0]

    def clear_hints(self) -> None:
        self.home.pop("partlabel", None)
        self.home.pop("parttype", None)
        self.inner.pop("label", None)
        self.inner["mountpoints"] = []
        self.inner["name"] = "opened"

    def close(self) -> None:
        self.home["children"] = []

    def add_second_home(self, **extra: Any) -> dict[str, Any]:
        second = {
            "name": "vdb",
            "type": "disk",
            "size": 256 * GiB,
            "children": [
                {
                    "name": "vdb1",
                    "type": "part",
                    "size": 128 * GiB,
                    "fstype": "crypto_LUKS",
                    "uuid": "55555555-5555-4555-8555-555555555555",
                    "partlabel": "home",
                    "children": [],
                }
            ],
        }
        second["children"][0].update(extra)
        self.tree["blockdevices"].append(second)
        return second["children"][0]

    def run(self) -> eh.Result:
        return eh.analyze(json.dumps(self.tree), self.dumps, **self.options)


@pytest.fixture
def data() -> Data:
    return Data()


def test_default_vilna_home_can_be_kept(data: Data) -> None:
    r = data.run()
    assert r.status == "found"
    assert r.partition == "/dev/vda3"
    assert r.can_keep
    assert (r.luks_version, r.filesystem, r.size) == (2, "btrfs", 128 * GiB)
    assert r.problems == []
    assert r.evidence == ["mount", "label"]
    assert "verify" in r.warnings


def test_luks1_is_supported_with_a_warning(data: Data) -> None:
    data.home["fsver"] = "1"
    data.dumps["/dev/vda3"] = LUKS1
    r = data.run()
    assert r.can_keep and r.luks_version == 1
    assert "luks1" in r.warnings
    parsed = eh.parse_luksdump(LUKS1)
    assert parsed.offset == 4096 * 512


@pytest.mark.parametrize(
    "mount", ["/home", "/home/", "/var/home", "/mnt/home", "/mnt/old/home", "/sysroot/home"]
)
def test_home_mountpoints(data: Data, mount: str) -> None:
    data.clear_hints()
    data.inner["mountpoints"] = [mount]
    r = data.run()
    assert r.can_keep and r.evidence == ["mount"]


def test_legacy_single_mountpoint(data: Data) -> None:
    data.clear_hints()
    del data.inner["mountpoints"]
    data.inner["mountpoint"] = "/home"
    assert data.run().can_keep


@pytest.mark.parametrize(
    "label",
    [
        "homework",
        "home-backup",
        "my home",
        "homes",
        "not-home",
        "home2",
        "backup",
        "",
        "root",
    ],
)
def test_other_labels_do_not_identify_home(data: Data, label: str) -> None:
    data.clear_hints()
    data.home["partlabel"] = label
    data.inner["label"] = label
    data.dumps["/dev/vda3"] = LUKS2.replace("(no label)", label or "(no label)")
    assert data.run().status == "not_found"


@pytest.mark.parametrize(
    "mount",
    [
        "/homework",
        "/home/example",
        "/run/media/live/home",
        "/srv/home",
        "/media/home",
        "/mnt/home-backup",
        "[SWAP]",
    ],
)
def test_other_mountpoints_do_not_identify_home(data: Data, mount: str) -> None:
    data.clear_hints()
    data.inner["mountpoints"] = [mount]
    r = data.run()
    assert r.status == "not_found"
    assert not r.can_keep


@pytest.mark.parametrize(
    ("where", "key", "value", "why"),
    [
        ("home", "partlabel", "vilna-home", "label"),
        ("home", "label", "HOME", "label"),
        ("inner", "label", "домашні теки", "label"),
        ("inner", "name", "cr_home", "mapper"),
        ("inner", "name", "/dev/mapper/cr_home", "mapper"),
        ("home", "parttype", "933ac7e1-2eb4-4f13-b844-0e14e2aef915", "parttype"),
        ("home", "parttype", "0d5e9c3a-6c1b-4f57-9a0e-2b7f1d8a4c11", "parttype"),
    ],
)
def test_weak_hints(data: Data, where: str, key: str, value: str, why: str) -> None:
    data.clear_hints()
    (data.home if where == "home" else data.inner)[key] = value
    r = data.run()
    assert r.can_keep and r.partition == "/dev/vda3"
    assert r.evidence == [why]


def test_label_in_the_luks_header(data: Data) -> None:
    data.clear_hints()
    data.dumps["/dev/vda3"] = LUKS2.replace("(no label)", "vilna-home")
    assert data.run().evidence == ["label"]


@pytest.mark.parametrize(
    "source",
    [
        "/dev/vda3",
        "/dev/mapper/opened",
        f"UUID={HOME_FS}",
        f'UUID="{HOME_FS}"',
        "PARTUUID=aaaaaaaa-0000-4000-8000-000000000003",
        f"/dev/disk/by-uuid/{HOME_FS}",
        "/dev/disk/by-partuuid/aaaaaaaa-0000-4000-8000-000000000003",
        "LABEL=My Files",
        "PARTLABEL=Previous home data",
        r"/dev/disk/by-label/My\x20Files",
        f"/dev/mapper/luks-{HOME_LUKS}",
    ],
)
def test_fstab_references(data: Data, source: str) -> None:
    data.clear_hints()
    data.inner["label"] = "My Files"
    data.home["partlabel"] = "Previous home data"
    data.options["fstab"] = (
        "# previous system\n" + source.replace(" ", r"\040") + " /home btrfs defaults 0 0\n"
    )
    r = data.run()
    assert r.can_keep, r.problems
    assert r.evidence == ["fstab"]


def test_crypttab_of_the_previous_vilna_home(data: Data) -> None:
    data.clear_hints()
    data.inner["name"] = "cr_home"
    data.options["crypttab"] = (
        f"cr_root UUID={ROOT_LUKS} none x-initrd.attach\n"
        "cr_home /dev/disk/by-partuuid/aaaaaaaa-0000-4000-8000-000000000003 "
        "/etc/example-key-location luks,x-sdbootutil.ignore\n"
    )
    data.options["fstab"] = (
        "/dev/mapper/cr_root / btrfs defaults 0 0\n/dev/mapper/cr_home /home btrfs defaults 0 0\n"
    )
    r = data.run()
    assert r.can_keep, r.problems
    assert r.evidence == ["fstab", "crypttab", "mapper"]
    assert "example-key-location" not in json.dumps(r.as_dict())
    assert "example-key-location" not in repr(eh.parse_crypttab(data.options["crypttab"]))

    data.close()
    closed = data.run()
    assert closed.partition == "/dev/vda3"
    assert not closed.can_keep
    assert closed.problems == ["closed"]
    assert closed.evidence == ["fstab", "crypttab"]


def test_closed_container_is_identified_but_not_confirmed(data: Data) -> None:
    data.close()
    r = data.run()
    assert (r.status, r.partition, r.can_keep) == ("found", "/dev/vda3", False)
    assert r.problems == ["closed"]
    assert "recovery key" in " ".join(r.messages("en"))


def test_mounted_home_wins_over_a_stray_label(data: Data) -> None:
    data.add_second_home()
    assert data.run().partition == "/dev/vda3"
    data.clear_hints()
    data.home["partlabel"] = "vilna-home"
    r = data.run()
    assert (r.status, r.can_keep) == ("ambiguous", False)
    assert r.candidates == ["/dev/vda3", "/dev/vdb1"]


def test_fstab_and_mount_that_disagree_are_ambiguous(data: Data) -> None:
    data.add_second_home()
    data.options["fstab"] = "/dev/vdb1 /home btrfs defaults 0 0\n"
    r = data.run()
    assert r.status == "ambiguous" and not r.can_keep


@pytest.mark.parametrize("source", ["/dev/vda1", "/dev/missing", "/srv/bind"])
def test_unresolved_or_unencrypted_fstab_home_is_not_replaced_by_a_label(
    data: Data, source: str
) -> None:
    data.inner["mountpoints"] = []
    data.options["fstab"] = f"{source} /home ext4 defaults 0 0\n"
    r = data.run()
    assert r.status == "unresolved_home" and not r.can_keep


def test_unencrypted_home_is_not_reported(data: Data) -> None:
    data.home.clear()
    data.home.update(
        name="vda3",
        type="part",
        size=128 * GiB,
        fstype="ext4",
        label="home",
        mountpoints=["/home"],
    )
    data.dumps = {}
    assert data.run().status == "not_found"


@pytest.mark.parametrize(
    "target",
    [
        "/dev/vda3",
        "vda3",
        "/dev/mapper/opened",
        "/dev/vda",
        f"UUID={HOME_LUKS}",
        f"UUID={HOME_FS}",
        "PARTUUID=aaaaaaaa-0000-4000-8000-000000000003",
    ],
)
def test_target_root_must_not_overwrite_home(data: Data, target: str) -> None:
    data.options["target_root"] = target
    r = data.run()
    assert not r.can_keep
    assert "target_overlap" in r.problems


def test_another_overwritten_device(data: Data) -> None:
    data.options["overwrite"] = ["/dev/vda1", "/dev/vda3"]
    assert data.run().problems == ["target_overlap"]
    data.options["overwrite"] = ["/dev/vda1"]
    assert data.run().can_keep


def test_overlapping_partition_ranges(data: Data) -> None:
    data.home["start"] = data.root["start"] + 2048
    r = data.run()
    assert {"target_overlap", "size"} <= set(r.problems)


def test_target_root_is_required_for_a_positive_answer(data: Data) -> None:
    del data.options["target_root"]
    assert data.run().problems == ["target_missing"]


@pytest.mark.parametrize("mount", ["/", "/mnt/old", "/sysroot", "/boot"])
def test_shared_with_the_previous_system(data: Data, mount: str) -> None:
    if mount == "/mnt/old":
        mount = "/mnt/old/usr"
    data.inner["mountpoints"] = ["/home", mount]
    r = data.run()
    assert not r.can_keep and "system" in r.problems


def test_fstab_shows_a_system_on_the_same_container(data: Data) -> None:
    data.options["fstab"] = (
        f"UUID={HOME_FS} / btrfs subvol=@ 0 0\nUUID={HOME_FS} /home btrfs subvol=@home 0 0\n"
    )
    assert "system" in data.run().problems


def test_root_partition_type_and_crypttab_role(data: Data) -> None:
    data.home["parttype"] = "4f68bce3-e8cd-4db1-96e7-fbcaf984b709"
    assert "system" in data.run().problems
    data.home.pop("parttype")
    data.options["crypttab"] = "cr_root /dev/vda3 none luks\n"
    assert "system" in data.run().problems


def test_separate_home_is_preferred_to_a_root_with_a_home_label(data: Data) -> None:
    data.inner["mountpoints"] = []
    data.root["children"][0]["label"] = "home"
    r = data.run()
    assert r.partition == "/dev/vda3" and r.can_keep
    data.clear_hints()
    r = data.run()
    assert r.partition == "/dev/vda2" and "system" in r.problems


@pytest.mark.parametrize(
    ("old", "new", "problem"),
    [
        ("Version:        2", "Version:        3", "luks_version"),
        (HOME_LUKS, ROOT_LUKS, "dump_mismatch"),
        ("cipher: aes-xts-plain64", "cipher: null-plain", "cipher"),
        ("0: crypt", "0: linear", "cipher"),
        ("Keyslots:\n  0: luks2", "Keyslots:\n  0: unknown", "no_keyslots"),
        ("Digest ID:  0", "Digest ID:  (none)", "no_keyslots"),
        ("Priority:   normal", "Priority:   ignore", "no_keyslots"),
        ("PBKDF:      argon2id", "PBKDF:      unknown", "no_keyslots"),
        (
            "Flags:          (no flags)",
            "Flags:          (no flags)\nRequirements:   mandatory\n\tonline-reencrypt-v2",
            "reencrypt",
        ),
        ("length: (whole device)", "length: 999999999999 [bytes]", "size"),
        ("offset: 16777216 [bytes]", "offset: 999999999999 [bytes]", "size"),
        (
            "LUKS header information",
            "LUKS header information for /dev/vda2",
            "dump_mismatch",
        ),
    ],
)
def test_luks2_refusals(data: Data, old: str, new: str, problem: str) -> None:
    assert old in LUKS2
    data.dumps["/dev/vda3"] = LUKS2.replace(old, new, 1)
    r = data.run()
    assert not r.can_keep
    assert problem in r.problems


def test_several_segments_and_tokens(data: Data) -> None:
    extra = (
        "  1: crypt\n        offset: 33554432 [bytes]\n"
        "        length: (whole device)\n        cipher: aes-xts-plain64\n\n"
    )
    data.dumps["/dev/vda3"] = LUKS2.replace("Keyslots:", extra + "Keyslots:", 1)
    assert "reencrypt" in data.run().problems

    token = "Tokens:\n  0: systemd-tpm2\n        tpm2-pcrs: 7\n        Keyslot: 0\n"
    data.dumps["/dev/vda3"] = LUKS2.replace("Tokens:\n", token)
    assert data.run().problems == ["hardware_only"]

    second = (
        "  1: luks2\n        Priority:   normal\n"
        "        PBKDF:      pbkdf2\n        Digest ID:  0\n"
    )
    data.dumps["/dev/vda3"] = data.dumps["/dev/vda3"].replace("Tokens:", second + "Tokens:")
    assert data.run().can_keep
    data.dumps["/dev/vda3"] = LUKS2.replace(
        "Tokens:\n", token.replace("systemd-tpm2", "systemd-recovery")
    )
    assert data.run().can_keep


def test_luks1_refusals_and_missing_dump(data: Data) -> None:
    data.home["fsver"] = "1"
    data.dumps["/dev/vda3"] = LUKS1.replace("ENABLED", "DISABLED")
    assert data.run().problems == ["no_keyslots"]
    data.dumps["/dev/vda3"] = LUKS1
    data.home["fsver"] = "2"
    assert data.run().problems == ["dump_mismatch"]
    data.home["fsver"] = "1"
    data.home.pop("uuid")
    assert "dump_mismatch" in data.run().problems
    data.dumps = {}
    assert data.run().problems == ["dump_missing"]


@pytest.mark.parametrize("fs", ["btrfs", "ext2", "ext3", "ext4", "xfs", "f2fs"])
def test_supported_filesystems(data: Data, fs: str) -> None:
    data.inner["fstype"] = fs
    assert data.run().can_keep


@pytest.mark.parametrize(
    "fs", [None, "", "ntfs", "vfat", "exfat", "swap", "LVM2_member", "reiserfs", "crypto_LUKS"]
)
def test_unsupported_filesystems(data: Data, fs: str | None) -> None:
    data.inner["fstype"] = fs
    r = data.run()
    assert not r.can_keep and "filesystem" in r.problems


def test_fstab_filesystem_conflict(data: Data) -> None:
    data.options["fstab"] = "/dev/vda3 /home ext4 defaults 0 0\n"
    assert data.run().problems == ["fs_conflict"]


@pytest.mark.parametrize("kind", ["lvm", "crypt", "part"])
def test_nested_layout(data: Data, kind: str) -> None:
    data.inner["children"] = [{"name": "nested", "type": kind, "size": GiB}]
    assert "layout" in data.run().problems


def test_two_opened_devices(data: Data) -> None:
    other = copy.deepcopy(data.inner)
    other["name"] = "opened2"
    data.home["children"].append(other)
    assert "layout" in data.run().problems


@pytest.mark.parametrize("size", [None, 0, -1, True, 32 * MiB, "128G", 1.5, 1024 * GiB, GiB + 1])
def test_bad_sizes(data: Data, size: Any) -> None:
    data.home["size"] = size
    r = data.run()
    assert not r.can_keep and "size" in r.problems


def test_inner_and_used_sizes_and_numeric_strings(data: Data) -> None:
    data.home["size"] = str(data.home["size"])
    assert data.run().can_keep
    data.inner["fsused"] = data.inner["size"] + 1
    assert "size" in data.run().problems
    data.inner["fsused"] = MiB
    assert data.run().can_keep
    data.inner["size"] = 128 * GiB
    assert data.run().problems == ["size"]
    data.inner["size"] = 64 * GiB
    data.home["start"] = 500 * 1024 * 1024 * 1024 // 512
    assert "size" in data.run().problems


@pytest.mark.parametrize("fstype", ["BitLocker", "tcrypt"])
def test_other_encryption(data: Data, fstype: str) -> None:
    data.home["fstype"] = fstype
    r = data.run()
    assert not r.can_keep and "not_luks" in r.problems


def test_read_only(data: Data) -> None:
    data.inner["ro"] = True  # opened read-only just to look inside
    assert data.run().can_keep
    data.disk["ro"] = "1"
    assert data.run().problems == ["read_only"]


def test_cloned_filesystem(data: Data) -> None:
    second = data.add_second_home(partlabel="copy")
    second["children"] = [
        {
            "name": "copy",
            "type": "crypt",
            "size": GiB,
            "fstype": "btrfs",
            "uuid": HOME_FS,
        }
    ]
    r = data.run()
    assert not r.can_keep and "shared" in r.problems


def test_whole_disk_encryption_is_not_a_partition(data: Data) -> None:
    home = copy.deepcopy(data.home)
    home.update(name="vdb", type="disk")
    data.disk["children"].pop()
    data.tree["blockdevices"].append(home)
    data.dumps = {"/dev/vdb": LUKS2}
    r = data.run()
    assert r.partition == "/dev/vdb"
    assert r.problems == ["not_partition"]


def test_full_paths_from_lsblk(data: Data) -> None:
    def convert(n: dict[str, Any]) -> None:
        prefix = "/dev/mapper/" if n["type"] == "crypt" else "/dev/"
        n["name"] = prefix + n["name"]
        n["path"] = n["name"]
        for c in n.get("children", []):
            convert(c)

    convert(data.disk)
    data.inner["name"] = data.inner["path"] = "/dev/mapper/cr_home"
    r = data.run()
    assert r.can_keep and r.partition == "/dev/vda3"


@pytest.mark.parametrize(
    "text",
    [
        "",
        "not json",
        "[]",
        "{}",
        '{"blockdevices": {}}',
        '{"blockdevices": [1]}',
        '{"blockdevices": [], "blockdevices": []}',
        '{"blockdevices": [{"name": "vda"}]}',
        '{"blockdevices": [{"name": "vda", "type": "disk", "children": {}}]}',
        '{"blockdevices": [{"name": "vda", "type": "disk", "mountpoints": "/"}]}',
        '{"blockdevices": [{"name": "vda", "type": "disk", "label": 5}]}',
        '{"blockdevices": [{"name": "\\ud800", "type": "disk"}]}',
        "[" * 100000,
    ],
)
def test_bad_lsblk(text: str) -> None:
    with pytest.raises(eh.InputError):
        eh.analyze(text, enable=True)


def test_tree_limits(data: Data) -> None:
    n: dict[str, Any] = {"name": "end", "type": "part"}
    for i in range(eh.MAX_DEPTH + 1):
        n = {"name": f"n{i}", "type": "part", "children": [n]}
    with pytest.raises(eh.InputError):
        eh.parse_lsblk(json.dumps({"blockdevices": [n]}))
    many = [{"name": f"d{i}", "type": "disk"} for i in range(eh.MAX_DEVICES + 1)]
    with pytest.raises(eh.InputError):
        eh.parse_lsblk(json.dumps({"blockdevices": many}))


@pytest.mark.parametrize(
    "text",
    [
        "",
        "something else",
        LUKS2 + LUKS2,
        LUKS2.replace("Version:        2", "Version:        two"),
        LUKS2.replace(f"UUID:           {HOME_LUKS}\n", ""),
        LUKS2.replace("offset: 16777216 [bytes]", "offset: unknown"),
        LUKS2.replace("Epoch:", f"UUID: {ROOT_LUKS}\nEpoch:"),
        LUKS1.replace("Payload offset: 4096", "Payload offset: bad"),
        LUKS1.replace("Key Slot 1: DISABLED", "Key Slot 1: STRANGE"),
        LUKS2.split("Data segments:")[0],
    ],
)
def test_bad_luks_dumps(text: str) -> None:
    with pytest.raises(eh.InputError):
        eh.parse_luksdump(text)


@pytest.mark.parametrize(
    "change",
    [
        {"target_root": "/dev/missing"},
        {"overwrite": ["/dev/missing"]},
        {"fstab": "broken line\n"},
        {"crypttab": "broken\n"},
        {"fstab": "x" * (eh.MAX_OTHER_BYTES + 1)},
        {"crypttab": "x" * (eh.MAX_LINE_CHARS + 1)},
    ],
)
def test_bad_options(data: Data, change: dict[str, Any]) -> None:
    data.options.update(change)
    with pytest.raises(eh.InputError):
        data.run()


@pytest.mark.parametrize("refs", [("/dev/missing",), ("/dev/vda1",), ("/dev/vda3", "vda3")])
def test_dumps_for_wrong_or_repeated_devices(data: Data, refs: tuple[str, ...]) -> None:
    data.dumps = {ref: LUKS2 for ref in refs}
    with pytest.raises(eh.InputError):
        data.run()


def test_messages_in_both_languages(data: Data) -> None:
    r = data.run().as_dict()
    assert len(r["messages"]["en"]) == len(r["messages"]["uk"])
    assert r["messages"]["en"] != r["messages"]["uk"]
    for en, uk in eh.TEXTS.values():
        assert en and uk and en != uk
        assert any("а" <= ch.lower() <= "я" or ch.lower() in "іїєґ" for ch in uk)


@pytest.mark.parametrize("value", [None, "", "0", "true", "yes"])
def test_disabled_by_default(
    data: Data,
    value: str | None,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    if value is not None:
        monkeypatch.setenv(eh.ENABLE_ENV, value)
    data.options.pop("enable")
    with pytest.raises(eh.DisabledError):
        data.run()

    def no_read(*args: Any, **kwargs: Any) -> str:
        raise AssertionError("a disabled command must not read input")

    monkeypatch.setattr(eh, "read_recorded", no_read)
    assert eh.main(["--lsblk", "missing.json"]) == 2
    assert eh.ENABLE_ENV in capsys.readouterr().err


@pytest.fixture
def files(data: Data, tmp_path: Path) -> list[str]:
    (tmp_path / "lsblk.json").write_text(json.dumps(data.tree), encoding="utf-8")
    (tmp_path / "home.txt").write_text(LUKS2, encoding="utf-8")
    return [
        "--lsblk",
        str(tmp_path / "lsblk.json"),
        "--luks",
        "/dev/vda3",
        str(tmp_path / "home.txt"),
        "--target-root",
        "/dev/vda2",
    ]


def test_cli_exit_codes(
    files: list[str],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    before = {p.name: p.read_bytes() for p in tmp_path.iterdir()}
    monkeypatch.setenv(eh.ENABLE_ENV, "1")
    assert eh.main([*files, "--json"]) == 0
    out = json.loads(capsys.readouterr().out)
    assert out["partition"] == "/dev/vda3" and out["can_keep"] is True
    monkeypatch.delenv(eh.ENABLE_ENV)
    assert eh.main([*files, "--enable", "--lang", "uk"]) == 0
    assert "домашній" in capsys.readouterr().out
    assert eh.main([*files, "--enable", "--overwrite", "/dev/vda"]) == 1
    capsys.readouterr()
    assert eh.main(["--enable"]) == 2
    assert eh.main(["--enable", "--lsblk", str(tmp_path / "missing")]) == 2
    assert eh.main([*files, "--enable", "--overwrite", "/dev/missing"]) == 2
    assert eh.main([*files, "--enable", "--unknown"]) == 2
    assert eh.main(["--help"]) == 0
    assert {p.name: p.read_bytes() for p in tmp_path.iterdir()} == before


def test_cli_reads_fstab_and_crypttab(
    files: list[str], tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    (tmp_path / "fstab").write_text("/dev/mapper/cr_home /home btrfs defaults 0 0\n")
    (tmp_path / "crypttab").write_text(f"cr_home UUID={HOME_LUKS} none luks\n")
    args = [
        *files,
        "--enable",
        "--fstab",
        str(tmp_path / "fstab"),
        "--crypttab",
        str(tmp_path / "crypttab"),
        "--json",
    ]
    assert eh.main(args) == 0
    assert "crypttab" in json.loads(capsys.readouterr().out)["evidence"]


def test_input_file_limits(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    p = tmp_path / "input"
    p.write_bytes(b"a" * 16)
    assert eh.read_recorded(str(p), 16) == "a" * 16
    with pytest.raises(eh.InputError):
        eh.read_recorded(str(p), 15)
    link = tmp_path / "link"
    link.symlink_to(p)
    fifo = tmp_path / "fifo"
    os.mkfifo(fifo)
    for bad in (link, fifo, tmp_path):
        with pytest.raises(eh.InputError):
            eh.read_recorded(str(bad))
    p.write_bytes(b"\xff\xfe")
    with pytest.raises(eh.InputError):
        eh.read_recorded(str(p))
    p.write_bytes(b"a\x00b")
    with pytest.raises(eh.InputError):
        eh.read_recorded(str(p))
    p.write_bytes(b" " * (eh.MAX_LSBLK_BYTES + 1))
    assert eh.main(["--enable", "--lsblk", str(p)]) == 2
    assert "larger than" in capsys.readouterr().err


@pytest.mark.parametrize("path", ["/dev/null", "/dev/vda3", "/proc/self/status", "/sys/block"])
def test_devices_and_system_paths_are_refused_before_opening(
    path: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    def refuse(*args: Any, **kwargs: Any) -> int:
        raise AssertionError("must not open this path")

    monkeypatch.setattr(eh.os, "open", refuse)
    with pytest.raises(eh.InputError):
        eh.read_recorded(path)


def test_module_does_not_import_subprocess_or_network_modules() -> None:
    tree = ast.parse(Path(eh.__file__).read_text(encoding="utf-8"))
    imported: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imported.update(a.name.split(".")[0] for a in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            imported.add(node.module.split(".")[0])
    assert not imported & {"subprocess", "socket", "urllib", "http", "requests"}
