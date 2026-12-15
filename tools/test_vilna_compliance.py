#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Tests of tools/vilna_compliance.py (wave 10, D175).

The checks get a fake probe (FakeProbe) or a made-up tree in a temporary folder
(SystemProbe on a root); nothing here reads the real computer's state, uses the network or
needs root. Every name, host, address, serial number and date in these tests is invented.
Run: python3 tools/test_vilna_compliance.py  (pytest runs it too)
"""

from __future__ import annotations

import ast
import contextlib
import copy
import datetime as dt
import io
import json
import os
import re
import stat
import struct
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import vilna_compliance as vc  # noqa: E402

SOURCE = HERE / "vilna_compliance.py"
NOW = dt.datetime(2026, 12, 15, 12, 0, tzinfo=dt.UTC).timestamp()
DAY = 86400
LANGS = (
    "uk", "en", "es", "pl", "de", "fr", "it", "ro",
    "cs", "lt", "ca", "ca@valencia", "gl", "eu", "pt",
)  # fmt: skip
IS_ROOT = hasattr(os, "geteuid") and os.geteuid() == 0

# Invented personal data that must never reach a report.
PERSON = "oksana"
HOSTNAME = "oksana-vygadana-laptop"
SECRET_IP = "203.0.113.9"  # documentation range
SERIAL = "SN-INVENTED-7731-QQ"
RAW_MACHINE_ID = "0123456789abcdef0123456789abcdef"
VPN_NAME = "Oksana home VPN 203.0.113.7"

TCP_HEADER = (
    "  sl  local_address rem_address   st tx_queue rx_queue tr tm->when retrnsmt   uid  "
    "timeout inode\n"
)
V4_LOOPBACK = "0100007F"  # 127.0.0.1 as /proc/net/tcp writes it
V4_ANY = "00000000"
V4_SECRET = "097100CB"  # 203.0.113.9
V6_LOOPBACK = "00000000000000000000000001000000"
V6_ANY = "0" * 32
V6_MAPPED_LOOPBACK = "0000000000000000" + "FFFF0000" + "0100007F"


def tcp_row(addr: str, port: int | str, state: str = "0A", n: int = 0) -> str:
    port_hex = port if isinstance(port, str) else f"{port:04X}"
    return (
        f"   {n}: {addr}:{port_hex} 00000000:0000 {state} 00000000:00000000 00:00000000 "
        "00000000     0        0 12345 1 0000000000000000 100 0 0 10 0\n"
    )


def tcp_table(*rows: str) -> str:
    return TCP_HEADER + "".join(rows)


class FakeProbe(vc.Probe):
    """A computer made of dictionaries. A value that is a ProbeError is raised."""

    def __init__(self, files=None, dirs=None, commands=None, mtimes=None, now=NOW):
        self.files: dict[str, object] = dict(files or {})
        self.dirs: dict[str, object] = dict(dirs or {})
        self.commands: dict[tuple, object] = dict(commands or {})
        self.mtimes: dict[str, object] = dict(mtimes or {})
        self._now = now
        self.asked: list[str] = []

    def variant(self, files=None, dirs=None, commands=None, mtimes=None, drop=()):
        other = copy.deepcopy(self)
        other.files.update(files or {})
        other.dirs.update(dirs or {})
        other.commands.update(commands or {})
        other.mtimes.update(mtimes or {})
        for path in drop:
            for table in (other.files, other.dirs, other.mtimes):
                table.pop(path, None)
        return other

    @staticmethod
    def _value(table, key):
        if key not in table:
            raise vc.ProbeError("missing")
        value = table[key]
        if isinstance(value, vc.ProbeError):
            raise value
        return value

    def read_bytes(self, path, limit=vc.MAX_FILE):
        self.asked.append(path)
        value = self._value(self.files, path)
        data = value.encode("utf-8") if isinstance(value, str) else value
        if len(data) > limit:
            raise vc.ProbeError("too_big")
        return data

    def tail_bytes(self, path, size=vc.MAX_HISTORY_TAIL):
        self.asked.append(path)
        value = self._value(self.files, path)
        data = value.encode("utf-8") if isinstance(value, str) else value
        return data[-size:]

    def listdir(self, path):
        self.asked.append(path)
        return list(self._value(self.dirs, path))

    def mtime(self, path):
        if path in self.mtimes:
            return self._value(self.mtimes, path)
        if path in self.files:
            self._value(self.files, path)
            return NOW
        if path in self.dirs:
            self._value(self.dirs, path)
            return NOW
        raise vc.ProbeError("missing")

    def run(self, argv):
        self.asked.append(" ".join(argv))
        return self._value(self.commands, tuple(argv))

    def now(self):
        return self._now


def gs(schema, key):
    return ("gsettings", "get", schema, key)


def good_system() -> FakeProbe:
    """A made-up computer on which every check passes."""
    mountinfo = (
        "22 1 0:21 / /proc rw,nosuid shared:5 - proc proc rw\n"
        "29 1 0:27 /@/.snapshots/12/snapshot / rw,noatime shared:1 - btrfs /dev/mapper/cr_root "
        "rw,ssd,space_cache=v2\n"
        "31 29 0:27 /@/home /home rw,noatime shared:2 - btrfs /dev/mapper/cr_root rw\n"
    )
    history = (
        "# Fri Dec 11 08:00:00 2026 zypp history\n"
        "2026-12-10 08:01:02|install|vilna-gloxi|1.2.3|x86_64||repo-1|abcdef|\n"
    )
    return FakeProbe(
        files={
            vc.MOUNTINFO: mountinfo,
            f"{vc.SYS_BLOCK}/dm-0/dm/name": "cr_root\n",
            f"{vc.SYS_BLOCK}/dm-0/dm/uuid": "CRYPT-LUKS2-0f0e0d0c0b0a0908-cr_root\n",
            vc.TPM + "/tpm_version_major": "2\n",
            vc.CRYPTTAB: "# invented\ncr_root UUID=aaaa none x-initrd.attach,tpm2-device=auto\n",
            vc.SECURE_BOOT_VAR: bytes([6, 0, 0, 0, 1]),
            vc.LOCKDOWN: "none [integrity] confidentiality\n",
            vc.ZYPP_HISTORY: history,
            vc.GDM_CONFIGS[0]: "[daemon]\n#AutomaticLoginEnable=true\nWaylandEnable=true\n",
            vc.FIREWALLD_CGROUP: "812\n",
            vc.FIREWALLD_CONF: "# invented\nDefaultZone=public\n",
            vc.SELINUX_ENFORCE: "1",
            vc.ACCOUNTS: "root:x:0:0::/root:/bin/bash\n"
            + f"{PERSON}:x:1000:1000::/home/{PERSON}:/bin/bash\n",
            vc.SHADOW: f"root:!:19700:::::\n{PERSON}:$6$invented$hash:19700:0:99999:7:::\n",
            vc.SSHD_CONFIG: "# invented\nPort 22\nPermitRootLogin no\n",
            vc.TCP_TABLES[0]: tcp_table(tcp_row(V4_LOOPBACK, 631), tcp_row(V4_ANY, 5353, "07")),
            vc.TCP_TABLES[1]: tcp_table(tcp_row(V6_LOOPBACK, 631)),
            vc.MACHINE_ID: RAW_MACHINE_ID + "\n",
            vc.OS_RELEASE: 'NAME="Vilna"\nID=vilna\nVERSION_ID="2026.12"\n',
        },
        dirs={
            vc.SYS_BLOCK: ["dm-0", "nvme0n1"],
            vc.SNAPPER_CONFIGS: ["root"],
            vc.EFI: [],
            vc.SYSTEM_SLICE: ["firewalld.service"],
        },
        commands={
            gs(*vc.GSETTINGS_KEYS[0]): "true\n",
            gs(*vc.GSETTINGS_KEYS[1]): "uint32 0\n",
            gs(*vc.GSETTINGS_KEYS[2]): "uint32 300\n",
            vc.NMCLI: f"{VPN_NAME}:vpn\nHome Wi-Fi:802-11-wireless\n",
        },
        mtimes={vc.RPM_DBS[0]: NOW - 5 * DAY},
    )


def run_one(check_id: str, probe: vc.Probe, policy: vc.Policy | None = None) -> vc.Result:
    func = dict(vc.CHECKS)[check_id]
    return vc.run_check(probe, policy or vc.Policy(), check_id, func)


def msgids_of_source() -> set[str]:
    tree = ast.parse(SOURCE.read_text(encoding="utf-8"))
    return {
        n.args[0].value
        for n in ast.walk(tree)
        if isinstance(n, ast.Call)
        and isinstance(n.func, ast.Name)
        and n.func.id == "N_"
        and n.args
        and isinstance(n.args[0], ast.Constant)
    }


class Good(unittest.TestCase):
    def test_the_good_system_passes_everything(self):
        report = vc.collect(good_system(), now_check := vc.Policy())
        self.assertIsNotNone(now_check)
        bad = [(r.id, r.code) for r in report.results if r.status != vc.PASS]
        self.assertEqual(bad, [])
        self.assertEqual(report.exit_code, 0)
        self.assertTrue(report.to_dict()["summary"]["compliant"])

    def test_there_are_fourteen_checks_with_their_own_functions(self):
        self.assertEqual(len(vc.CHECKS), 14)
        self.assertEqual(len(set(vc.CHECK_IDS)), 14)
        for check_id, func in vc.CHECKS:
            self.assertEqual(func.__name__, "check_" + check_id)
        doc = vc.__doc__ or ""
        for check_id in vc.CHECK_IDS:
            self.assertIn(check_id, doc)

    def test_a_check_asks_only_the_probe(self):
        probe = good_system()
        run_one("firewall", probe)
        self.assertIn(vc.FIREWALLD_CGROUP, probe.asked)

    def test_every_reason_is_a_marked_english_key(self):
        keys = msgids_of_source()
        probes = [good_system(), FakeProbe()]
        for kind in vc.ProbeError.KINDS:
            probes.append(AllFail(kind))
        for probe in probes:
            for r in vc.collect(probe).results:
                self.assertIn(r.msgid, keys, r.id)
        for msgid in vc.WHY.values():
            self.assertIn(msgid, keys)


class AllFail(vc.Probe):
    """Every question fails with the same kind."""

    def __init__(self, kind):
        self.kind = kind

    def _fail(self, *a, **k):
        raise vc.ProbeError(self.kind)

    read_bytes = tail_bytes = listdir = mtime = run = _fail

    def now(self):
        return NOW


class Exploding(vc.Probe):
    def read_bytes(self, path, limit=0):
        raise RuntimeError(f"secret /home/{PERSON} {HOSTNAME} {SECRET_IP}")

    tail_bytes = listdir = mtime = run = read_bytes

    def now(self):
        return NOW


class Failures(unittest.TestCase):
    def test_a_probe_that_cannot_answer_gives_unknown_not_a_guess(self):
        for kind in ("denied", "too_big", "not_regular", "outside_root", "unavailable", "bad"):
            report = vc.collect(AllFail(kind))
            for r in report.results:
                self.assertEqual(r.status, vc.UNKNOWN, (kind, r.id, r.code))
            self.assertEqual(report.exit_code, 3)
            self.assertFalse(report.to_dict()["summary"]["compliant"])

    def test_missing_everything_never_raises_and_never_passes_by_accident(self):
        report = vc.collect(AllFail("missing"))
        passed = [r.id for r in report.results if r.status == vc.PASS]
        self.assertEqual(passed, ["autologin"])  # the default of GDM is "no autologin"
        self.assertEqual(vc.collect(FakeProbe()).exit_code, 1)

    def test_an_exception_is_unknown_and_its_text_is_dropped(self):
        report = vc.collect(Exploding())
        self.assertTrue(all(r.status == vc.UNKNOWN for r in report.results))
        text = vc.render_json(report) + vc.render_text(report)
        for secret in (PERSON, HOSTNAME, SECRET_IP, "RuntimeError"):
            self.assertNotIn(secret, text)

    def test_a_check_with_the_wrong_id_is_refused(self):
        wrong = vc.run_check(
            good_system(), vc.Policy(), "firewall", lambda p, q: vc.ok("selinux", "x", "x")
        )
        self.assertEqual((wrong.id, wrong.status), ("firewall", vc.UNKNOWN))

    def test_a_result_holds_whole_numbers_only(self):
        for params in ({"n": "text"}, {"n": True}, {"n": 1.5}, {"n": None}):
            with self.assertRaises(TypeError):
                vc.Result("x", vc.PASS, "c", "m {n}", params)
        with self.assertRaises(TypeError):
            vc.Result("x", vc.PASS, "c", "m", {}, ("22",))
        with self.assertRaises(ValueError):
            vc.Result("x", "maybe", "c", "m")


class DiskEncryption(unittest.TestCase):
    def check(self, probe):
        return run_one("disk_encryption", probe)

    def test_luks_root(self):
        self.assertEqual(self.check(good_system()).code, "luks")

    def test_root_on_a_plain_partition_fails(self):
        probe = good_system().variant(
            files={
                vc.MOUNTINFO: "29 1 259:2 / / rw - ext4 /dev/nvme0n1p2 rw\n",
            }
        )
        self.assertEqual(
            (self.check(probe).status, self.check(probe).code), (vc.FAIL, "not_encrypted")
        )

    def test_lvm_on_luks(self):
        probe = good_system().variant(
            files={
                f"{vc.SYS_BLOCK}/dm-1/dm/name": "system-root\n",
                f"{vc.SYS_BLOCK}/dm-1/dm/uuid": "LVM-aaaa\n",
                f"{vc.SYS_BLOCK}/dm-0/dm/uuid": "CRYPT-LUKS2-aaaa-cr_lvm\n",
                vc.MOUNTINFO: "29 1 0:27 / / rw - ext4 /dev/mapper/system-root rw\n",
            },
            dirs={
                vc.SYS_BLOCK: ["dm-0", "dm-1"],
                f"{vc.SYS_BLOCK}/dm-1/slaves": ["dm-0"],
            },
        )
        self.assertEqual(self.check(probe).status, vc.PASS)

    def test_lvm_without_luks_fails(self):
        probe = good_system().variant(
            files={
                f"{vc.SYS_BLOCK}/dm-0/dm/name": "system-root\n",
                f"{vc.SYS_BLOCK}/dm-0/dm/uuid": "LVM-aaaa\n",
                vc.MOUNTINFO: "29 1 0:27 / / rw - ext4 /dev/mapper/system-root rw\n",
            },
            dirs={f"{vc.SYS_BLOCK}/dm-0/slaves": ["nvme0n1p3"]},
        )
        self.assertEqual(self.check(probe).status, vc.FAIL)

    def test_a_loop_of_slaves_ends(self):
        probe = good_system().variant(
            files={
                f"{vc.SYS_BLOCK}/dm-0/dm/uuid": "LVM-x\n",
                f"{vc.SYS_BLOCK}/dm-1/dm/uuid": "LVM-y\n",
            },
            dirs={
                f"{vc.SYS_BLOCK}/dm-0/slaves": ["dm-1"],
                f"{vc.SYS_BLOCK}/dm-1/slaves": ["dm-0"],
            },
        )
        self.assertEqual(self.check(probe).status, vc.FAIL)

    def test_a_chain_deeper_than_the_limit_is_not_followed(self):
        files = {vc.MOUNTINFO: "1 1 0:1 / / rw - ext4 /dev/dm-0 rw\n"}
        dirs = {}
        for n in range(0, 12):
            files[f"{vc.SYS_BLOCK}/dm-{n}/dm/uuid"] = "LVM-x\n"
            dirs[f"{vc.SYS_BLOCK}/dm-{n}/slaves"] = [f"dm-{n + 1}"]
        files[f"{vc.SYS_BLOCK}/dm-11/dm/uuid"] = "CRYPT-LUKS2-deep\n"
        self.assertEqual(self.check(FakeProbe(files, dirs)).status, vc.FAIL)

    def test_dm_node_source(self):
        probe = good_system().variant(
            files={vc.MOUNTINFO: "29 1 0:27 / / rw - btrfs /dev/dm-0 rw\n"}
        )
        self.assertEqual(self.check(probe).status, vc.PASS)

    def test_other_crypt_targets_are_not_luks(self):
        for uuid in (
            "CRYPT-PLAIN-cr_root",
            "CRYPT-VERITY-aaaa-cr_root",
            "CRYPT-TCRYPT-x",
            "crypt-luks2-x",
        ):
            probe = good_system().variant(files={f"{vc.SYS_BLOCK}/dm-0/dm/uuid": uuid + "\n"})
            self.assertEqual(self.check(probe).status, vc.FAIL, uuid)

    def test_hostile_mount_sources_are_unknown(self):
        for source in (
            "/dev/mapper/cr_root\u202e",
            "/dev/mapper/cr\\040root",
            "/dev/mapper/" + "a" * 5000,
            "/dev/mapper/../../etc/shadow",
            "/dev/mapper/\x1b[31mred",
            "/dev/mapper/cr_root;reboot",
            "/dev/mapper/unknown_name",
        ):
            probe = good_system().variant(
                files={vc.MOUNTINFO: f"29 1 0:27 / / rw - btrfs {source} rw\n"}
            )
            self.assertEqual(self.check(probe).status, vc.UNKNOWN, source)

    def test_other_root_kinds_are_unknown(self):
        for source in ("overlay", "composefs", "none"):
            probe = good_system().variant(
                files={vc.MOUNTINFO: f"29 1 0:27 / / rw - overlay {source} rw\n"}
            )
            self.assertEqual(self.check(probe).code, "root_unknown")

    def test_mountinfo_shapes(self):
        base = good_system()
        later_wins = (
            "29 1 0:27 / / rw - ext4 /dev/sda1 rw\n"
            "30 1 0:28 / / rw - btrfs /dev/mapper/cr_root rw\n"
        )
        self.assertEqual(self.check(base.variant(files={vc.MOUNTINFO: later_wins})).status, vc.PASS)
        for text in ("", "\n\n", "garbage\n", "1 2 3 4 5 6 - \n", "1 1 0:1 / / rw\n", "a\0b\0\n"):
            self.assertEqual(
                self.check(base.variant(files={vc.MOUNTINFO: text})).status, vc.UNKNOWN, repr(text)
            )

    def test_a_huge_mountinfo_is_not_trusted(self):
        big = "1 1 0:1 / /x rw - tmpfs tmpfs rw\n" * (vc.MAX_PROC_LINES + 10)
        probe = good_system().variant(files={vc.MOUNTINFO: big})
        self.assertEqual(
            (self.check(probe).status, self.check(probe).code), (vc.UNKNOWN, "unreadable_too_big")
        )
        probe = good_system().variant(files={vc.MOUNTINFO: "x" * (5 * 1024 * 1024)})
        self.assertEqual(self.check(probe).code, "unreadable_too_big")


class TpmUnlock(unittest.TestCase):
    def check(self, probe):
        return run_one("tpm_unlock", probe)

    def test_bound(self):
        self.assertEqual(self.check(good_system()).code, "tpm_bound")

    def test_no_tpm(self):
        probe = good_system().variant(drop=(vc.TPM + "/tpm_version_major",))
        self.assertEqual((self.check(probe).status, self.check(probe).code), (vc.FAIL, "no_tpm"))

    def test_a_tpm_whose_version_cannot_be_read(self):
        probe = good_system().variant(drop=(vc.TPM + "/tpm_version_major",), dirs={vc.TPM: []})
        self.assertEqual(self.check(probe).code, "tpm_version_unknown")

    def test_old_tpm(self):
        probe = good_system().variant(files={vc.TPM + "/tpm_version_major": "1\n"})
        self.assertEqual(self.check(probe).code, "tpm_old")

    def test_not_used_by_crypttab(self):
        for text in (
            "cr_root UUID=aaaa none x-initrd.attach\n",
            "# cr_root UUID=aaaa none tpm2-device=auto\n",
            "cr_root UUID=aaaa none luks,notpm2-device=auto\n",
            "",
        ):
            probe = good_system().variant(files={vc.CRYPTTAB: text})
            self.assertEqual(self.check(probe).code, "tpm_unused", text)

    def test_crypttab_missing_denied_and_huge(self):
        self.assertEqual(self.check(good_system().variant(drop=(vc.CRYPTTAB,))).code, "no_crypttab")
        denied = good_system().variant(files={vc.CRYPTTAB: vc.ProbeError("denied")})
        self.assertEqual(self.check(denied).code, "unreadable_denied")
        huge = good_system().variant(files={vc.CRYPTTAB: "# x\n" * (vc.MAX_PROC_LINES + 5)})
        self.assertEqual(self.check(huge).code, "unreadable_too_big")

    def test_tpm_options_after_other_options_and_spaces(self):
        text = "cr_root\tUUID=aaaa\tnone\tluks,discard,tpm2-device=auto,x-initrd.attach  # note\n"
        self.assertEqual(
            self.check(good_system().variant(files={vc.CRYPTTAB: text})).status, vc.PASS
        )


class SecureBootAndLockdown(unittest.TestCase):
    def test_secure_boot_values(self):
        probe = good_system()
        self.assertEqual(run_one("secure_boot", probe).code, "on")
        off = probe.variant(files={vc.SECURE_BOOT_VAR: bytes([6, 0, 0, 0, 0])})
        self.assertEqual(run_one("secure_boot", off).code, "off")
        for data in (b"", b"\x01", bytes([6, 0, 0, 0, 1, 0]), b"\xff" * 5, bytes([6, 0, 0, 0, 2])):
            odd = probe.variant(files={vc.SECURE_BOOT_VAR: data})
            self.assertEqual(run_one("secure_boot", odd).status, vc.UNKNOWN, data)

    def test_secure_boot_without_uefi_or_without_the_variable(self):
        no_var = good_system().variant(drop=(vc.SECURE_BOOT_VAR,), dirs={vc.EFI: []})
        self.assertEqual(run_one("secure_boot", no_var).code, "no_variable")
        legacy = good_system().variant(drop=(vc.SECURE_BOOT_VAR, vc.EFI))
        self.assertEqual(
            (run_one("secure_boot", legacy).status, run_one("secure_boot", legacy).code),
            (vc.FAIL, "legacy_boot"),
        )
        denied = good_system().variant(files={vc.SECURE_BOOT_VAR: vc.ProbeError("denied")})
        self.assertEqual(run_one("secure_boot", denied).code, "unreadable_denied")

    def test_lockdown_modes(self):
        probe = good_system()
        cases = {
            "none [integrity] confidentiality": vc.PASS,
            "none integrity [confidentiality]": vc.PASS,
            "[none] integrity confidentiality": vc.FAIL,
            "none [integrity] [confidentiality]": vc.UNKNOWN,
            "none integrity confidentiality": vc.UNKNOWN,
            "[integrity\u202e] none": vc.UNKNOWN,
            "[evil] none": vc.UNKNOWN,
            "": vc.UNKNOWN,
            "\x1b[31m[none]": vc.UNKNOWN,
            "[none]" * 50: vc.UNKNOWN,
        }
        for text, status in cases.items():
            got = run_one("kernel_lockdown", probe.variant(files={vc.LOCKDOWN: text})).status
            self.assertEqual(got, status, text)
        self.assertEqual(
            run_one("kernel_lockdown", probe.variant(drop=(vc.LOCKDOWN,))).status, vc.UNKNOWN
        )


class UpdateAge(unittest.TestCase):
    def history(self, *dates: str) -> str:
        return "".join(f"{d}|install|pkg|1.0|x86_64||repo|abc|\n" for d in dates)

    def check(self, probe, **kw):
        return run_one("update_age", probe, vc.Policy(**kw))

    def bare(self, history: str | None, rpm_age_days: float | None):
        files, mtimes = {}, {}
        if history is not None:
            files[vc.ZYPP_HISTORY] = history
        if rpm_age_days is not None:
            mtimes[vc.RPM_DBS[0]] = NOW - rpm_age_days * DAY
        return FakeProbe(files=files, mtimes=mtimes)

    def test_recent_and_old(self):
        self.assertEqual(self.check(good_system()).code, "recent")
        old = self.bare(self.history("2026-10-01 10:00:00"), 60)
        self.assertEqual((self.check(old).status, self.check(old).code), (vc.FAIL, "old"))

    def test_the_limit_itself_passes_one_day_more_fails(self):
        self.assertEqual(self.check(self.bare(None, 30.2)).status, vc.PASS)
        self.assertEqual(self.check(self.bare(None, 31.2)).status, vc.FAIL)
        self.assertEqual(self.check(self.bare(None, 31.2), max_update_age_days=60).status, vc.PASS)
        self.assertEqual(self.check(self.bare(None, 8), max_update_age_days=7).status, vc.FAIL)

    def test_the_newer_of_history_and_database_counts(self):
        probe = self.bare(self.history("2026-12-14 10:00:00"), 200)
        self.assertEqual(self.check(probe).status, vc.PASS)
        probe = self.bare(self.history("2026-01-14 10:00:00"), 2)
        self.assertEqual(self.check(probe).status, vc.PASS)

    def test_dates_in_the_future_are_not_used(self):
        probe = self.bare(self.history("2030-01-01 00:00:00"), 100)
        self.assertEqual(self.check(probe).status, vc.FAIL)
        only_future = self.bare(self.history("2030-01-01 00:00:00"), None)
        self.assertEqual(self.check(only_future).code, "future")
        future_mtime = FakeProbe(mtimes={vc.RPM_DBS[0]: NOW + 400 * DAY})
        self.assertEqual(self.check(future_mtime).code, "future")

    def test_no_source_and_garbage(self):
        self.assertEqual(self.check(FakeProbe()).code, "no_source")
        junk = "\n".join(
            [
                "9999-99-99 99:99:99|x",
                "2026-13-45 00:00:00|x",
                "\0\0\0",
                "x" * 100000,
                "{0}|%s",
                "٢٠٢٦-١٢-١٠ 10:00:00|x",
            ]
        )
        self.assertEqual(self.check(self.bare(junk, None)).code, "no_source")
        self.assertEqual(self.check(self.bare("x" * 5_000_000, None)).code, "no_source")

    def test_an_unreadable_history_falls_back_to_the_database(self):
        probe = FakeProbe(
            files={vc.ZYPP_HISTORY: vc.ProbeError("denied")}, mtimes={vc.RPM_DBS[1]: NOW - DAY}
        )
        self.assertEqual(self.check(probe).status, vc.PASS)

    def test_the_age_in_the_report_is_a_capped_number(self):
        r = self.check(self.bare(None, 20000), max_update_age_days=3650)
        self.assertEqual((r.status, r.params["days"]), (vc.FAIL, 20000))
        self.assertIn("20000 days", r.text())
        r = self.check(self.bare(None, 200000), max_update_age_days=3650)
        self.assertEqual(r.params["days"], 99999)


class ScreenLock(unittest.TestCase):
    def probe(self, enabled="true", delay="uint32 0", idle="uint32 300"):
        return good_system().variant(
            commands={
                gs(*vc.GSETTINGS_KEYS[0]): enabled,
                gs(*vc.GSETTINGS_KEYS[1]): delay,
                gs(*vc.GSETTINGS_KEYS[2]): idle,
            }
        )

    def check(self, probe, **kw):
        return run_one("screen_lock", probe, vc.Policy(**kw))

    def test_locks_in_time(self):
        r = self.check(self.probe())
        self.assertEqual((r.status, r.params["minutes"]), (vc.PASS, 5))
        self.assertEqual(self.check(self.probe(idle="uint32 900")).status, vc.PASS)
        self.assertEqual(self.check(self.probe(idle="900")).status, vc.PASS)

    def test_too_late_lock_off_never_idle(self):
        self.assertEqual(self.check(self.probe(idle="uint32 901")).code, "too_late")
        self.assertEqual(
            self.check(self.probe(idle="uint32 600", delay="uint32 400")).code, "too_late"
        )
        self.assertEqual(self.check(self.probe(enabled="false")).code, "lock_off")
        self.assertEqual(self.check(self.probe(idle="uint32 0")).code, "never_idle")
        self.assertEqual(
            self.check(self.probe(idle="uint32 1800"), max_lock_minutes=30).status, vc.PASS
        )

    def test_hostile_output_is_unknown(self):
        for value in (
            "uint32 99999999999",
            "uint32 -1",
            "uint32 3.5",
            "uint32 \u0663\u0660\u0660",
            "uint32 300; reboot",
            "uint32 300\nuint32 0",
            "'evil'",
            "",
            "uint32 " + "9" * 5000,
            "\x1b[31muint32 300",
        ):
            self.assertEqual(self.check(self.probe(idle=value)).status, vc.UNKNOWN, repr(value))
        for value in ("True", "1", "yes", "true;", "tru\u0435"):
            self.assertEqual(self.check(self.probe(enabled=value)).status, vc.UNKNOWN, repr(value))

    def test_no_gsettings(self):
        probe = good_system().variant(
            commands={gs(*vc.GSETTINGS_KEYS[2]): vc.ProbeError("unavailable")}
        )
        self.assertEqual(self.check(probe).code, "unreadable_unavailable")


class Autologin(unittest.TestCase):
    def check(self, text, path=vc.GDM_CONFIGS[0]):
        return run_one("autologin", FakeProbe(files={path: text}))

    def test_on_in_any_spelling(self):
        for text in (
            "[daemon]\nAutomaticLoginEnable=true\n",
            "[daemon]\nAutomaticLoginEnable = True\r\n",
            "[daemon]\nTimedLoginEnable=1\n",
            "[DAEMON]\nautomaticloginenable=yes\n",
        ):
            self.assertEqual(self.check(text).status, vc.FAIL, text)
        self.assertEqual(
            self.check("[daemon]\nAutomaticLoginEnable=true\n", vc.GDM_CONFIGS[1]).status, vc.FAIL
        )

    def test_off_or_not_in_the_daemon_section(self):
        for text in (
            "[daemon]\nAutomaticLoginEnable=false\n",
            "[daemon]\n# AutomaticLoginEnable=true\n",
            "[security]\nAutomaticLoginEnable=true\n",
            "AutomaticLoginEnable=true\n",
            "",
        ):
            self.assertEqual(self.check(text).code, "off", text)

    def test_missing_and_denied(self):
        self.assertEqual(run_one("autologin", FakeProbe()).code, "default_off")
        denied = FakeProbe(files={vc.GDM_CONFIGS[0]: vc.ProbeError("denied")})
        self.assertEqual(run_one("autologin", denied).status, vc.UNKNOWN)
        huge = FakeProbe(files={vc.GDM_CONFIGS[0]: "#\n" * 30000})
        self.assertEqual(run_one("autologin", huge).status, vc.UNKNOWN)


class Firewall(unittest.TestCase):
    def check(self, probe):
        return run_one("firewall", probe)

    def test_running(self):
        self.assertEqual(self.check(good_system()).code, "running")
        no_conf = good_system().variant(drop=(vc.FIREWALLD_CONF,))
        self.assertEqual(self.check(no_conf).status, vc.PASS)

    def test_stopped_absent_and_unknown(self):
        stopped = good_system().variant(
            drop=(vc.FIREWALLD_CGROUP,), files={vc.FIREWALLD_UNITS[0]: ""}
        )
        self.assertEqual(self.check(stopped).code, "stopped")
        empty = good_system().variant(files={vc.FIREWALLD_CGROUP: "\n", vc.FIREWALLD_UNITS[1]: ""})
        self.assertEqual(self.check(empty).code, "stopped")
        absent = good_system().variant(drop=(vc.FIREWALLD_CGROUP,))
        self.assertEqual(self.check(absent).code, "absent")
        no_cgroup = good_system().variant(drop=(vc.FIREWALLD_CGROUP, vc.SYSTEM_SLICE))
        self.assertEqual(self.check(no_cgroup).code, "no_cgroup")

    def test_trusted_default_zone(self):
        for text in ("DefaultZone=trusted\n", "DefaultZone = TRUSTED\n"):
            probe = good_system().variant(files={vc.FIREWALLD_CONF: text})
            self.assertEqual(self.check(probe).code, "trusted_zone")
        probe = good_system().variant(files={vc.FIREWALLD_CONF: "#DefaultZone=trusted\n"})
        self.assertEqual(self.check(probe).status, vc.PASS)
        probe = good_system().variant(files={vc.FIREWALLD_CONF: vc.ProbeError("denied")})
        self.assertEqual(self.check(probe).code, "unreadable_denied")


class Selinux(unittest.TestCase):
    def test_modes(self):
        probe = good_system()
        self.assertEqual(run_one("selinux", probe).code, "enforcing")
        self.assertEqual(
            run_one("selinux", probe.variant(files={vc.SELINUX_ENFORCE: "0"})).code, "permissive"
        )
        for text in ("2", "", "enforcing", "1\n1", "\u0661"):
            got = run_one("selinux", probe.variant(files={vc.SELINUX_ENFORCE: text}))
            self.assertEqual(got.status, vc.UNKNOWN, text)

    def test_not_enabled_or_not_readable(self):
        probe = good_system().variant(
            drop=(vc.SELINUX_ENFORCE,), files={vc.LSM_LIST: "lockdown,capability,yama\n"}
        )
        self.assertEqual(
            (run_one("selinux", probe).status, run_one("selinux", probe).code),
            (vc.FAIL, "disabled"),
        )
        loaded = probe.variant(files={vc.LSM_LIST: "lockdown,selinux,bpf\n"})
        self.assertEqual(run_one("selinux", loaded).code, "no_enforce")
        neither = good_system().variant(drop=(vc.SELINUX_ENFORCE,))
        self.assertEqual(run_one("selinux", neither).status, vc.UNKNOWN)
        denied = good_system().variant(files={vc.SELINUX_ENFORCE: vc.ProbeError("denied")})
        self.assertEqual(run_one("selinux", denied).code, "unreadable_denied")


class Snapshots(unittest.TestCase):
    def check(self, probe):
        return run_one("snapshots", probe)

    def mount(self, root, fstype="btrfs"):
        return {vc.MOUNTINFO: f"29 1 0:27 {root} / rw - {fstype} /dev/mapper/cr_root rw\n"}

    def test_booted_from_a_snapshot(self):
        self.assertEqual(self.check(good_system()).code, "booted_snapshot")

    def test_snapper_configured_or_nothing(self):
        plain = good_system().variant(files=self.mount("/@/root"))
        self.assertEqual(self.check(plain).code, "snapper")
        none = plain.variant(dirs={vc.SNAPPER_CONFIGS: []})
        self.assertEqual((self.check(none).status, self.check(none).code), (vc.FAIL, "none"))
        missing = plain.variant(drop=(vc.SNAPPER_CONFIGS,))
        self.assertEqual(self.check(missing).code, "none")
        ext4 = good_system().variant(files=self.mount("/", "ext4"), drop=(vc.SNAPPER_CONFIGS,))
        self.assertEqual(self.check(ext4).code, "no_btrfs")

    def test_look_alikes_do_not_count(self):
        for root in (
            "/@/.snapshots/12/snapshotX",
            "/@/.snapshots/x/snapshot",
            "/.snapshots/12",
            "/@/.snapshots//snapshot",
        ):
            probe = good_system().variant(files=self.mount(root), dirs={vc.SNAPPER_CONFIGS: []})
            self.assertEqual(self.check(probe).code, "none", root)
        not_btrfs = good_system().variant(
            files=self.mount("/@/.snapshots/1/snapshot", "ext4"), dirs={vc.SNAPPER_CONFIGS: []}
        )
        self.assertEqual(self.check(not_btrfs).status, vc.FAIL)

    def test_odd_config_names_and_denied(self):
        odd = good_system().variant(
            files=self.mount("/@/root"), dirs={vc.SNAPPER_CONFIGS: ["\u202e", "a b", "x" * 100]}
        )
        self.assertEqual(self.check(odd).code, "none")
        denied = good_system().variant(
            files=self.mount("/@/root"), dirs={vc.SNAPPER_CONFIGS: vc.ProbeError("denied")}
        )
        self.assertEqual(self.check(denied).code, "unreadable_denied")


class VpnProfile(unittest.TestCase):
    def check(self, output):
        return run_one("vpn_profile", good_system().variant(commands={vc.NMCLI: output}))

    def test_counts(self):
        r = self.check("Work:vpn\nHome:wireguard\nCafe:802-11-wireless\n")
        self.assertEqual((r.status, r.params["n"]), (vc.PASS, 2))
        self.assertEqual(self.check("Home:802-3-ethernet\n").status, vc.FAIL)
        self.assertEqual(self.check("").status, vc.FAIL)

    def test_a_colon_in_a_name(self):
        self.assertEqual(self.check("Work\\:backup\\:1:vpn\nA:B:wireguard\n").params["n"], 2)
        self.assertEqual(self.check("Name:with:colons:802-11-wireless\n").status, vc.FAIL)

    def test_look_alikes_and_junk_do_not_count(self):
        for line in (
            "x:vpn\u202e",
            "x:VPN",
            "x:vpn ; reboot",
            "vpn",
            ":",
            "x:wireguard\x00",
            "x: vpn extra",
        ):
            self.assertEqual(self.check(line + "\n").status, vc.FAIL, repr(line))

    def test_names_are_not_in_the_report(self):
        probe = good_system()
        text = vc.render_json(vc.collect(probe)) + vc.render_text(vc.collect(probe))
        self.assertNotIn("Oksana", text)
        self.assertNotIn("203.0.113", text)

    def test_nmcli_missing_and_huge_output(self):
        gone = good_system().variant(commands={vc.NMCLI: vc.ProbeError("unavailable")})
        self.assertEqual(run_one("vpn_profile", gone).status, vc.UNKNOWN)
        self.assertEqual(self.check("a:vpn\n" * 6000).code, "unreadable_too_big")


class EmptyPasswords(unittest.TestCase):
    def check(self, passwd=None, shadow=None):
        files = {}
        if passwd is not None:
            files[vc.ACCOUNTS] = passwd
        if shadow is not None:
            files[vc.SHADOW] = shadow
        return run_one("empty_passwords", FakeProbe(files=files))

    def test_clean(self):
        self.assertEqual(
            self.check("root:x:0:0::/root:/bin/bash\n", "root:!:1:::::\nbob:*:1::::::\n").code,
            "none_empty",
        )

    def test_empty_in_shadow_or_passwd_is_counted_not_named(self):
        r = self.check(
            "root:x:0:0::/root:/bin/bash\n", f"root:!:1:::::\n{PERSON}::1:::::\ntemp::1:::::\n"
        )
        self.assertEqual((r.status, r.params["n"]), (vc.FAIL, 2))
        self.assertNotIn(PERSON, r.text())
        r = self.check(f"{PERSON}::1000:1000::/home/{PERSON}:/bin/bash\n", vc.ProbeError("denied"))
        self.assertEqual((r.status, r.code), (vc.FAIL, "empty"))

    def test_no_permission_to_shadow_is_unknown_not_pass(self):
        r = run_one(
            "empty_passwords",
            FakeProbe(
                files={
                    vc.ACCOUNTS: "root:x:0:0::/root:/bin/bash\n",
                    vc.SHADOW: vc.ProbeError("denied"),
                }
            ),
        )
        self.assertEqual((r.status, r.code), (vc.UNKNOWN, "shadow_denied"))
        r = self.check("root:x:0:0::/root:/bin/bash\n")  # shadow is missing
        self.assertEqual(r.code, "shadow_denied")

    def test_odd_lines_do_not_count(self):
        passwd = "# comment\n\nbroken\nroot:x:0:0::/root:/bin/bash\n:::\n"
        self.assertEqual(self.check(passwd, "\n#\nbad\n").status, vc.PASS)
        self.assertEqual(self.check("root:x:0:0\n", "root:!!:1\nbob:!:1\n").status, vc.PASS)

    def test_passwd_unreadable_or_huge(self):
        self.assertEqual(self.check(vc.ProbeError("denied")).status, vc.UNKNOWN)
        self.assertEqual(self.check("a:x\n" * 30000, "").code, "unreadable_too_big")


class Listening(unittest.TestCase):
    def probe(self, v4=(), v6=(), **kw):
        files = {
            vc.TCP_TABLES[0]: tcp_table(*v4),
            vc.TCP_TABLES[1]: tcp_table(*v6),
        }
        files.update(kw.pop("files", {}))
        return good_system().variant(files=files, **kw)

    def test_loopback_and_other_states_are_not_open(self):
        probe = self.probe(
            [
                tcp_row(V4_LOOPBACK, 22),
                tcp_row("0200007F", 8080),
                tcp_row(V4_SECRET, 22, "01"),
                tcp_row(V4_ANY, 68, "07"),
            ],
            [tcp_row(V6_LOOPBACK, 22), tcp_row(V6_MAPPED_LOOPBACK, 22)],
        )
        self.assertEqual(run_one("open_ports", probe).code, "none_open")
        self.assertEqual(run_one("ssh_exposure", probe).code, "not_listening")

    def test_open_ports_are_listed_by_number_only(self):
        probe = self.probe(
            [tcp_row(V4_ANY, 8080), tcp_row(V4_SECRET, 22), tcp_row(V4_ANY, 8080)],
            [tcp_row(V6_ANY, 443)],
        )
        r = run_one("open_ports", probe)
        self.assertEqual((r.status, r.params["n"], r.ports), (vc.FAIL, 3, (22, 443, 8080)))
        out = vc.render_json(vc.collect(probe))
        self.assertNotIn("203.0.113", out)
        self.assertEqual(json.loads(out)["checks"][-1]["ports"], [22, 443, 8080])

    def test_the_list_of_ports_is_capped(self):
        rows = [tcp_row(V4_ANY, 2000 + n) for n in range(vc.MAX_PORTS + 8)]
        r = run_one("open_ports", self.probe(rows))
        self.assertEqual((r.params["n"], len(r.ports)), (vc.MAX_PORTS + 8, vc.MAX_PORTS))

    def test_ssh(self):
        probe = self.probe([tcp_row(V4_ANY, 22)])
        r = run_one("ssh_exposure", probe)
        self.assertEqual((r.status, r.code, r.ports), (vc.FAIL, "listening", (22,)))
        v6 = self.probe(v6=[tcp_row(V6_ANY, 22)])
        self.assertEqual(run_one("ssh_exposure", v6).status, vc.FAIL)

    def test_ssh_on_a_port_from_the_config(self):
        probe = self.probe(
            [tcp_row(V4_ANY, 2222)],
            files={vc.SSHD_CONFIG: "Port 2222\n"},
        )
        self.assertEqual(run_one("ssh_exposure", probe).ports, (2222,))
        from_dir = self.probe(
            [tcp_row(V4_ANY, 2200)],
            files={
                f"{vc.SSHD_CONFIG_D}/10-port.conf": "port 2200  # x\n",
                f"{vc.SSHD_CONFIG_D}/readme": "Port 80\n",
            },
            dirs={vc.SSHD_CONFIG_D: ["10-port.conf", "readme"]},
        )
        self.assertEqual(run_one("ssh_exposure", from_dir).status, vc.FAIL)
        other = self.probe([tcp_row(V4_ANY, 8080)])
        self.assertEqual(run_one("ssh_exposure", other).status, vc.PASS)
        self.assertEqual(run_one("open_ports", other).status, vc.FAIL)

    def test_match_blocks_and_bad_ports_in_the_config(self):
        for text in (
            "Match User x\nPort 2222\n",
            "Port 99999\nPort 0\nPort -5\nPort 22x\nPort \u0662\u0662\u0662\u0662\n",
        ):
            probe = self.probe([tcp_row(V4_ANY, 2222)], files={vc.SSHD_CONFIG: text})
            self.assertEqual(run_one("ssh_exposure", probe).status, vc.PASS, text)

    def test_unreadable_config_without_a_hit_is_unknown(self):
        probe = self.probe(files={vc.SSHD_CONFIG: vc.ProbeError("denied")})
        self.assertEqual(run_one("ssh_exposure", probe).code, "config_unreadable")
        hit = self.probe([tcp_row(V4_ANY, 22)], files={vc.SSHD_CONFIG: vc.ProbeError("denied")})
        self.assertEqual(run_one("ssh_exposure", hit).status, vc.FAIL)

    def test_malformed_rows_make_a_pass_unknown_but_not_a_fail_wrong(self):
        for row in (
            "   0: ZZZZZZZZ:0016 00000000:0000 0A x\n",
            "   0: 0100007F:00 00000000:0000 0A x\n",
            "   0: 0100007F:-016 00000000:0000 0A x\n",
            "   0: 0100007F:000016 00000000:0000 0A x\n",
            "   0: 0100007F0016 00000000:0000 0A x\n",
            "   0: 01007F:0016 00000000:0000 0A x\n",
            "   0: \u0661\u0660\u0660\u0660\u0660\u0660\u0667\u0046:0016 00000000:0000 0A x\n",
            "garbage 0A\n",
            "0A\n",
        ):
            probe = self.probe([row, tcp_row(V4_LOOPBACK, 631)])
            r = run_one("open_ports", probe)
            self.assertEqual((r.status, r.code), (vc.UNKNOWN, "bad_rows"), repr(row))
        mixed = self.probe(["garbage 0A\n", tcp_row(V4_ANY, 8080)])
        self.assertEqual(run_one("open_ports", mixed).status, vc.FAIL)

    def test_empty_and_odd_tables(self):
        for text in ("", TCP_HEADER, "\n\n\n", "\0" * 100):
            probe = self.probe(files={vc.TCP_TABLES[0]: text})
            self.assertIn(run_one("open_ports", probe).status, (vc.PASS, vc.UNKNOWN), repr(text))
        no_v6 = good_system().variant(drop=(vc.TCP_TABLES[1],))
        self.assertEqual(run_one("open_ports", no_v6).status, vc.PASS)
        no_v4 = good_system().variant(drop=(vc.TCP_TABLES[0],))
        self.assertEqual(run_one("open_ports", no_v4).code, "unreadable_missing")

    def test_a_huge_table_is_not_trusted(self):
        probe = self.probe(
            files={vc.TCP_TABLES[0]: TCP_HEADER + tcp_row(V4_LOOPBACK, 1) * (vc.MAX_PROC_LINES + 5)}
        )
        self.assertEqual(run_one("open_ports", probe).code, "unreadable_too_big")
        wide = self.probe(files={vc.TCP_TABLES[0]: "x" * (5 * 1024 * 1024)})
        self.assertEqual(run_one("ssh_exposure", wide).code, "unreadable_too_big")

    def test_address_parsing_matches_the_kernel_format(self):
        self.assertEqual(str(vc.parse_address("0100007F")), "127.0.0.1")
        self.assertEqual(str(vc.parse_address("097100CB")), SECRET_IP)
        self.assertEqual(str(vc.parse_address(V6_LOOPBACK)), "::1")
        self.assertEqual(str(vc.parse_address(V6_MAPPED_LOOPBACK)), "::ffff:127.0.0.1")
        self.assertEqual(str(vc.parse_address("B80D0120" + "0" * 16 + "01000000")), "2001:db8::1")
        self.assertIsNone(vc.parse_address("0100007"))
        self.assertIsNone(vc.parse_address("0100007G"))


class HostileEverywhere(unittest.TestCase):
    """Every file, listing and command output is the same hostile payload."""

    PAYLOADS = [
        b"A" * 900_000,
        b"\n" * 30000,
        b"x\0y\0\n" * 100,
        "\u202e\u2066evil \u200b\ufeff".encode(),
        b"\xff\xfe\x00bad utf8\n\xc3\x28\n",
        b"{0} {__class__} %s %n {n}\n",
        b"\x1b[31mEVIL\x1b[0m\n",
        "\u0663\u0660\u0660 \u0661\u0662\n".encode(),
        b"sl local_address\n   0: ZZZZ:ZZZZ 00000000:0000 0A\n",
        b"1 2 3:4 / / rw - btrfs /dev/mapper/" + b"a" * 5000 + b" rw\n",
        b"1 1 0:1 / / rw - btrfs /dev/dm-0 rw\n" + b"dm-0\n",
        b"[none] [integrity] [confidentiality]\n",
        b"2026-12-15 12:00:00|install|" * 5000,
        b"Port 22\n" * 20000,
        b"a:vpn\n" * 3000,
        b"root::0:0\n" * 100,
    ]

    class Any(vc.Probe):
        def __init__(self, payload: bytes):
            self.payload = payload

        def read_bytes(self, path, limit=vc.MAX_FILE):
            if len(self.payload) > limit:
                raise vc.ProbeError("too_big")
            return self.payload

        def tail_bytes(self, path, size=vc.MAX_HISTORY_TAIL):
            return self.payload[-size:]

        def listdir(self, path):
            return ["dm-0", "dm-1", "root", "a.conf", "\u202e", "x" * 5000, "../etc"]

        def mtime(self, path):
            return NOW - 1000 * DAY

        def run(self, argv):
            if len(self.payload) > vc.MAX_OUTPUT:
                raise vc.ProbeError("too_big")
            return self.payload.decode("utf-8", errors="replace")

        def now(self):
            return NOW

    def test_no_check_raises_and_nothing_hostile_reaches_the_report(self):
        for payload in self.PAYLOADS:
            probe = self.Any(payload)
            for check_id, func in vc.CHECKS:
                try:
                    result = func(probe, vc.Policy())
                except vc.ProbeError:
                    continue  # a refusal is allowed; run_check turns it into unknown
                self.assertIn(result.status, vc.STATUSES, (check_id, payload[:30]))
            report = vc.collect(probe)
            text = vc.render_json(report) + vc.render_text(report)
            for marker in ("EVIL", "evil", "\x1b", "\u202e", "__class__", "%n", "\0", "bad utf8"):
                self.assertNotIn(marker, text, (marker, payload[:30]))
            json.loads(vc.render_json(report))


class Privacy(unittest.TestCase):
    def test_the_report_has_no_personal_data(self):
        probe = good_system().variant(
            files={
                vc.OS_RELEASE: (
                    f'NAME="Vilna"\nID=vilna\nVERSION_ID="2026.12"\nHOSTNAME={HOSTNAME}\n'
                    f"SERIAL={SERIAL}\n"
                ),
                vc.TCP_TABLES[0]: tcp_table(tcp_row(V4_SECRET, 8080), tcp_row(V4_LOOPBACK, 631)),
                vc.TPM + "/serial": SERIAL,
                vc.SSHD_CONFIG: f"ListenAddress {SECRET_IP}\nAllowUsers {PERSON}\n",
            }
        )
        report = vc.collect(probe, salt="an invented organisation salt")
        for text in (vc.render_json(report), vc.render_text(report)):
            for secret in (
                PERSON,
                HOSTNAME,
                SECRET_IP,
                "203.0.113",
                SERIAL,
                RAW_MACHINE_ID,
                "Oksana",
                "invented organisation",
            ):
                self.assertNotIn(secret, text)
            self.assertNotRegex(text, r"\b\d{1,3}\.\d{1,3}\.\d{1,3}\.\d{1,3}\b")
            self.assertNotRegex(text, r"(?i)\b[0-9a-f]{2}(:[0-9a-f]{2}){5}\b")
            self.assertNotRegex(
                text, r"(?i)[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}"
            )
            self.assertNotIn("/home", text)
            self.assertNotIn("/dev/", text)

    def test_the_json_has_a_fixed_shape(self):
        data = json.loads(vc.render_json(vc.collect(good_system())))
        self.assertEqual(
            sorted(data),
            ["checks", "collected_on", "machine_id", "os", "policy", "schema", "summary", "tool"],
        )
        self.assertEqual(data["schema"], 1)
        self.assertEqual(data["collected_on"], "2026-12-15")
        self.assertEqual(data["os"], {"id": "vilna", "version": "2026.12"})
        self.assertEqual(data["summary"], {"pass": 14, "fail": 0, "unknown": 0, "compliant": True})
        for c in data["checks"]:
            self.assertEqual(sorted(c), ["code", "id", "reason", "status"])
            self.assertRegex(c["code"], r"^[a-z0-9_]+$")

    def test_os_release_keeps_plain_words_only(self):
        for text, expect in (
            ("ID=vilna\nVERSION_ID=1.2\n", ("vilna", "1.2")),
            ('ID="vilna os"\nVERSION_ID="1 2"\n', (None, None)),
            ("ID=" + "a" * 40 + "\nVERSION_ID=\u0661\n", (None, None)),
            ("ID=a/b\n", (None, None)),
            ("", (None, None)),
        ):
            info = vc.os_info(FakeProbe(files={vc.OS_RELEASE: text}))
            self.assertEqual((info["id"], info["version"]), expect, text)

    def test_machine_id_is_a_keyed_hash(self):
        probe = good_system()
        a = vc.machine_id(probe, "salt number one")
        b = vc.machine_id(probe, "salt number two")
        self.assertRegex(a, r"^[0-9a-f]{32}$")
        self.assertNotEqual(a, b)
        self.assertEqual(a, vc.machine_id(probe, "salt number one"))
        self.assertNotIn(a, RAW_MACHINE_ID)
        self.assertNotEqual(a, RAW_MACHINE_ID)
        other = probe.variant(files={vc.MACHINE_ID: "f" * 32})
        self.assertNotEqual(a, vc.machine_id(other, "salt number one"))
        self.assertEqual(vc.collect(probe).machine_id, vc.machine_id(probe, vc.PUBLIC_SALT))

    def test_a_bad_or_missing_machine_id_is_null(self):
        for value in (
            "",
            "short",
            "g" * 32,
            "0" * 31,
            "0" * 33,
            "\u0661" * 32,
            "0123456789abcdef0123456789abcde\n\n x",
        ):
            probe = good_system().variant(files={vc.MACHINE_ID: value})
            self.assertIsNone(vc.machine_id(probe, "salt number one"), value)
        self.assertIsNone(
            vc.machine_id(good_system().variant(drop=(vc.MACHINE_ID,)), "salt number one")
        )
        self.assertIsNone(
            vc.machine_id(
                good_system().variant(files={vc.MACHINE_ID: vc.ProbeError("denied")}),
                "salt number one",
            )
        )
        data = json.loads(vc.render_json(vc.collect(FakeProbe())))
        self.assertIsNone(data["machine_id"])


# --- the real probe on made-up trees -------------------------------------------------


def build_tree(root: Path, probe: FakeProbe | None = None) -> None:
    """Write the files of a FakeProbe under root (so SystemProbe reads them)."""
    probe = probe or good_system()
    for path, value in probe.files.items():
        if isinstance(value, vc.ProbeError):
            continue
        target = root / path.lstrip("/")
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(value.encode() if isinstance(value, str) else value)
    for path, names in probe.dirs.items():
        target = root / path.lstrip("/")
        target.mkdir(parents=True, exist_ok=True)
        if isinstance(names, list):
            for name in names:
                if re.fullmatch(r"[A-Za-z0-9._-]{1,64}", name) and not (target / name).exists():
                    (target / name).mkdir(exist_ok=True)
    for path, when in probe.mtimes.items():
        target = root / path.lstrip("/")
        target.parent.mkdir(parents=True, exist_ok=True)
        target.touch()
        os.utime(target, (when, when))


class Tmp(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name).resolve() / "root"
        self.root.mkdir()
        self.outside = Path(self._tmp.name).resolve() / "outside"
        self.outside.mkdir()

    def probe(self):
        return vc.SystemProbe(self.root, clock=lambda: NOW)


class RealProbe(Tmp):
    def test_reads_files_and_decodes_bytes(self):
        (self.root / "etc").mkdir()
        (self.root / "etc/a").write_bytes(b"caf\xc3\xa9 \xff\n")
        p = self.probe()
        self.assertEqual(p.read("/etc/a"), "café \ufffd\n")
        self.assertEqual(p.read_bytes("/etc/a"), b"caf\xc3\xa9 \xff\n")
        self.assertEqual(p.tail("/etc/a", 3), " \ufffd\n")
        self.assertEqual(p.tail_bytes("/etc/a", 3), b"\xa9 \xff\n"[-3:])
        self.assertEqual(p.now(), NOW)

    def test_missing_and_not_a_directory(self):
        (self.root / "f").write_text("x")
        p = self.probe()
        for path in ("/nope", "/f/inside", "/nope/deeper"):
            with self.assertRaises(vc.ProbeError) as cm:
                p.read(path)
            self.assertEqual(cm.exception.kind, "missing", path)
        with self.assertRaises(vc.ProbeError) as cm:
            p.listdir("/f")
        self.assertEqual(cm.exception.kind, "missing")

    @unittest.skipIf(IS_ROOT or not hasattr(os, "chmod"), "root can read everything")
    def test_permissions(self):
        (self.root / "etc").mkdir()
        secret = self.root / "etc/shadow"
        secret.write_text("root:!:1:::::\n")
        os.chmod(secret, 0)
        folder = self.root / "locked"
        folder.mkdir()
        (folder / "x").write_text("x")
        os.chmod(folder, 0)
        self.addCleanup(os.chmod, folder, 0o700)
        p = self.probe()
        for call in (
            lambda: p.read("/etc/shadow"),
            lambda: p.tail("/etc/shadow"),
            lambda: p.listdir("/locked"),
            lambda: p.read("/locked/x"),
        ):
            with self.assertRaises(vc.ProbeError) as cm:
                call()
            self.assertEqual(cm.exception.kind, "denied")
        r = run_one("empty_passwords", p)
        self.assertEqual(r.status, vc.UNKNOWN)

    def test_a_directory_a_fifo_and_a_device_are_not_regular_files(self):
        (self.root / "d").mkdir()
        p = self.probe()
        with self.assertRaises(vc.ProbeError) as cm:
            p.read("/d")
        self.assertEqual(cm.exception.kind, "not_regular")
        os.mkfifo(self.root / "pipe")
        with self.assertRaises(vc.ProbeError) as cm:
            p.read("/pipe")  # must not block
        self.assertEqual(cm.exception.kind, "not_regular")

    def test_the_size_limit_counts_bytes_actually_read(self):
        (self.root / "big").write_bytes(b"x" * 5000)
        p = self.probe()
        self.assertEqual(len(p.read("/big", 5000)), 5000)
        with self.assertRaises(vc.ProbeError) as cm:
            p.read("/big", 4999)
        self.assertEqual(cm.exception.kind, "too_big")
        self.assertEqual(len(p.tail_bytes("/big", 100)), 100)

    def test_links_cannot_leave_the_root(self):
        (self.outside / "shadow").write_text("outside\n")
        (self.root / "etc").mkdir()
        (self.root / "etc/inside").write_text("inside\n")
        os.symlink(self.outside / "shadow", self.root / "etc/passwd")
        os.symlink("inside", self.root / "etc/rel")
        os.symlink(self.outside, self.root / "link-dir")
        os.symlink("/etc/passwd", self.root / "etc/abs")
        p = self.probe()
        self.assertEqual(p.read("/etc/rel"), "inside\n")
        for path in (
            "/etc/passwd",
            "/link-dir/shadow",
            "/../outside/shadow",
            "/etc/../../outside/shadow",
            "/etc/abs",
        ):
            with self.assertRaises(vc.ProbeError) as cm:
                p.read(path)
            self.assertIn(cm.exception.kind, ("outside_root", "missing"), path)
        with self.assertRaises(vc.ProbeError):
            p.listdir("/link-dir")
        with self.assertRaises(vc.ProbeError):
            p.mtime("/link-dir/shadow")

    def test_bad_paths(self):
        p = self.probe()
        for path in ("relative", "", "/a\0b"):
            with self.assertRaises(vc.ProbeError) as cm:
                p.read(path)
            self.assertEqual(cm.exception.kind, "bad")

    def test_listdir_and_mtime(self):
        (self.root / "d").mkdir()
        for n in ("b", "a", "c"):
            (self.root / "d" / n).write_text("")
        os.utime(self.root / "d/a", (123456, 123456))
        p = self.probe()
        self.assertEqual(p.listdir("/d"), ["a", "b", "c"])
        self.assertEqual(p.mtime("/d/a"), 123456)
        self.assertTrue(p.exists("/d/a"))
        self.assertFalse(p.exists("/d/zz"))
        for n in range(vc.MAX_DIR + 1):
            (self.root / "d" / f"f{n}").write_text("")
        with self.assertRaises(vc.ProbeError) as cm:
            p.listdir("/d")
        self.assertEqual(cm.exception.kind, "too_big")

    def test_a_whole_tree_gives_the_same_answers_as_the_fake(self):
        build_tree(self.root)
        report = vc.collect(self.probe())
        by_id = {r.id: r for r in report.results}
        # The two commands do not run on a root other than "/".
        self.assertEqual(by_id["screen_lock"].code, "unreadable_unavailable")
        self.assertEqual(by_id["vpn_profile"].code, "unreadable_unavailable")
        for r in report.results:
            if r.id not in ("screen_lock", "vpn_profile"):
                self.assertEqual((r.id, r.status), (r.id, vc.PASS), r.code)
        self.assertEqual(report.exit_code, 3)

    @unittest.skipIf(IS_ROOT, "root can read everything")
    def test_a_tree_with_permissions_removed(self):
        build_tree(self.root)
        for path in (vc.CRYPTTAB, vc.SHADOW, vc.ACCOUNTS, vc.SELINUX_ENFORCE, vc.MOUNTINFO):
            os.chmod(self.root / path.lstrip("/"), 0)
        report = vc.collect(self.probe())
        by_id = {r.id: r for r in report.results}
        for check_id in (
            "tpm_unlock",
            "empty_passwords",
            "selinux",
            "disk_encryption",
            "snapshots",
        ):
            self.assertEqual((check_id, by_id[check_id].status), (check_id, vc.UNKNOWN))
        self.assertEqual(by_id["firewall"].status, vc.PASS)

    def test_an_empty_tree_never_raises(self):
        report = vc.collect(self.probe())
        self.assertEqual(len(report.results), 14)
        self.assertIn(report.exit_code, (1, 3))

    def test_a_hostile_tree(self):
        (self.root / "proc/net").mkdir(parents=True)
        (self.root / "proc/net/tcp").write_bytes(b"\xff\xfe" * 100000)
        (self.root / "proc/net/tcp6").write_bytes(b"x\n" * 40000)
        (self.root / "proc/self").mkdir()
        os.mkfifo(self.root / "proc/self/mountinfo")
        (self.root / "etc").mkdir()
        os.symlink("/etc/shadow", self.root / "etc/passwd")
        report = vc.collect(self.probe())
        by_id = {r.id: r for r in report.results}
        self.assertEqual(by_id["open_ports"].status, vc.UNKNOWN)
        self.assertEqual(by_id["disk_encryption"].code, "unreadable_not_regular")
        self.assertEqual(by_id["empty_passwords"].code, "unreadable_outside_root")


class Commands(Tmp):
    def fake_run(self, stdout=b"true\n", returncode=0, exc=None):
        def run(argv, **kw):
            self.calls.append((argv, kw))
            if exc:
                raise exc
            return subprocess.CompletedProcess(argv, returncode, stdout, b"")

        return run

    def setUp(self):
        super().setUp()
        self.calls = []

    def test_only_the_allowed_commands_run_and_never_through_a_shell(self):
        p = vc.SystemProbe("/")
        with mock.patch.object(subprocess, "run", self.fake_run()):
            self.assertEqual(
                p.run(("gsettings", "get", "org.gnome.desktop.session", "idle-delay")), "true\n"
            )
            self.assertEqual(p.run(vc.NMCLI), "true\n")
            for argv in (
                ("rm", "-rf", "/"),
                ("gsettings", "get", "org.gnome.desktop.session", "idle-delay; reboot"),
                ("gsettings", "set", "org.gnome.desktop.session", "idle-delay", "0"),
                ("gsettings", "get", "org.gnome.desktop.session"),
                ("nmcli", "-t", "-f", "NAME,TYPE,SECRETS", "connection", "show"),
                ("nmcli", "connection", "show"),
                (),
            ):
                with self.assertRaises(vc.ProbeError) as cm:
                    p.run(argv)
                self.assertEqual(cm.exception.kind, "unavailable", argv)
        self.assertEqual(len(self.calls), 2)
        for argv, kw in self.calls:
            self.assertIsInstance(argv, list)
            self.assertFalse(kw.get("shell"))
            self.assertEqual(kw["env"]["LC_ALL"], "C")
            self.assertLessEqual(kw["timeout"], 10)
            self.assertEqual(kw["stdin"], subprocess.DEVNULL)
            self.assertEqual(set(kw["env"]) - {"LC_ALL", "PATH", *vc.PASS_ENV}, set())

    def test_nothing_runs_for_a_root_other_than_slash(self):
        p = self.probe()
        with (
            mock.patch.object(subprocess, "run", side_effect=AssertionError("must not run")),
            self.assertRaises(vc.ProbeError) as cm,
        ):
            p.run(vc.NMCLI)
        self.assertEqual(cm.exception.kind, "unavailable")

    def test_failures_of_a_command(self):
        p = vc.SystemProbe("/")
        for kwargs, kind in (
            ({"returncode": 1}, "unavailable"),
            ({"exc": FileNotFoundError()}, "unavailable"),
            ({"exc": subprocess.TimeoutExpired("x", 5)}, "unavailable"),
            ({"exc": PermissionError()}, "unavailable"),
            ({"stdout": b"x" * (vc.MAX_OUTPUT + 1)}, "too_big"),
        ):
            with (
                mock.patch.object(subprocess, "run", self.fake_run(**kwargs)),
                self.assertRaises(vc.ProbeError) as cm,
            ):
                p.run(vc.NMCLI)
            self.assertEqual(cm.exception.kind, kind, kwargs)

    def test_the_real_computer_with_no_commands(self):
        """The real /proc and /sys, with the commands refused: a report, whatever it says."""
        with mock.patch.object(subprocess, "run", side_effect=FileNotFoundError):
            report = vc.collect(vc.SystemProbe("/"))
        self.assertEqual(len(report.results), 14)
        for r in report.results:
            self.assertIn(r.status, vc.STATUSES)
        json.loads(vc.render_json(report))


class NoNetwork(unittest.TestCase):
    NETWORK_MODULES = {
        "socket", "ssl", "urllib", "http", "ftplib", "smtplib", "poplib", "imaplib", "telnetlib",
        "xmlrpc", "socketserver", "asyncio", "requests", "httpx", "aiohttp", "webbrowser",
        "selectors", "select", "email", "uuid", "getpass", "pwd", "grp", "platform",
    }  # fmt: skip

    def test_the_source_imports_nothing_that_can_reach_a_network_or_name_a_person(self):
        tree = ast.parse(SOURCE.read_text(encoding="utf-8"))
        imported = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                imported |= {a.name.split(".")[0] for a in node.names}
            elif isinstance(node, ast.ImportFrom) and node.module:
                imported.add(node.module.split(".")[0])
        self.assertEqual(imported & self.NETWORK_MODULES, set())
        self.assertLessEqual(imported, {
            "argparse", "ast", "datetime", "gettext", "hashlib", "hmac", "ipaddress", "json", "os",
            "re", "stat", "subprocess", "sys", "unicodedata", "collections", "dataclasses",
            "__future__",
        })  # fmt: skip

    def test_the_only_commands_are_two_fixed_ones(self):
        source = SOURCE.read_text(encoding="utf-8")
        self.assertEqual(source.count("subprocess.run("), 1)
        self.assertNotIn("shell=True", source)
        self.assertNotIn("os.system", source)
        self.assertNotIn("os.popen", source)
        self.assertEqual({c[0] for c in vc.ALLOWED_COMMANDS}, {"gsettings", "nmcli"})
        self.assertEqual(len(vc.ALLOWED_COMMANDS), 4)

    def test_the_tool_writes_nothing_but_the_output_file(self):
        source = SOURCE.read_text(encoding="utf-8")
        for word in (
            "write_text",
            "write_bytes",
            "os.remove",
            "os.unlink",
            "os.rename",
            "shutil",
            "chmod",
            "os.mkdir",
        ):
            self.assertNotIn(word, source, word)
        self.assertEqual(source.count("os.write("), 1)


# --- command line ----------------------------------------------------------------------


def run_main(*argv: str, probe=None):
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        code = vc.main(list(argv), probe)
    return code, out.getvalue(), err.getvalue()


class CommandLine(Tmp):
    def test_the_default_prints_json_and_exit_codes(self):
        code, out, err = run_main(probe=good_system())
        self.assertEqual((code, err), (0, ""))
        self.assertEqual(json.loads(out)["summary"]["compliant"], True)
        code, out, _ = run_main(probe=good_system().variant(files={vc.SELINUX_ENFORCE: "0"}))
        self.assertEqual(code, 1)
        code, out, _ = run_main(probe=good_system().variant(files={vc.SELINUX_ENFORCE: "9"}))
        self.assertEqual(code, 3)
        code, _, _ = run_main("--only", "firewall,selinux", probe=good_system())
        self.assertEqual(code, 0)

    def test_no_network_is_the_default_and_the_only_mode(self):
        self.assertEqual(run_main("--no-network", probe=good_system())[0], 0)
        code, out, err = run_main("--network", probe=good_system())
        self.assertEqual((code, out), (2, ""))
        self.assertIn("never uses the network", err)
        self.assertEqual(run_main("--network", "--no-network", probe=good_system())[0], 2)

    def test_wrong_calls(self):
        for argv in (
            ["--format", "xml"],
            ["--only", "nope"],
            ["--only", ""],
            ["--max-update-age-days", "0"],
            ["--max-update-age-days", "99999"],
            ["--max-lock-minutes", "0"],
            ["--max-lock-minutes", "x"],
            ["--lang", "xx"],
            ["--lang", "../../etc"],
            ["--salt", "short"],
            [
                "--salt",
                "\u0434\u0443\u0436\u0435 \u0434\u043e\u0432\u0433\u0430 \u0441\u0456\u043b\u044c",
            ],
            ["--salt", "x" * 200],
            ["--salt-file", "/nonexistent/salt"],
            ["--root", "/nonexistent/root"],
            ["--bogus"],
        ):
            code, out, err = run_main(*argv)
            self.assertEqual((code, out), (2, ""), argv)
        self.assertEqual(run_main("--help")[0], 0)

    def test_list_and_policy(self):
        code, out, _ = run_main("--list")
        self.assertEqual((code, out.split()), (0, list(vc.CHECK_IDS)))
        code, out, _ = run_main(
            "--max-update-age-days", "90", "--max-lock-minutes", "5", probe=good_system()
        )
        self.assertEqual(
            json.loads(out)["policy"], {"max_lock_minutes": 5, "max_update_age_days": 90}
        )

    def test_salt_from_argument_file_and_environment(self):
        salt = "an invented salt for the tests"
        ids = set()
        for argv, env in (
            (["--salt", salt], {}),
            (["--salt-file", str(self.outside / "salt")], {}),
            ([], {"VILNA_COMPLIANCE_SALT": salt}),
        ):
            (self.outside / "salt").write_text(salt + "\n")
            with mock.patch.dict(os.environ, env):
                code, out, err = run_main(*argv, probe=good_system())
            data = json.loads(out)
            ids.add(data["machine_id"])
            self.assertNotIn("invented salt", out + err)
        self.assertEqual(len(ids), 1)
        self.assertNotEqual(ids.pop(), vc.machine_id(good_system(), vc.PUBLIC_SALT))

    def test_a_bad_environment_salt_is_refused(self):
        with mock.patch.dict(os.environ, {"VILNA_COMPLIANCE_SALT": "x"}):
            self.assertEqual(run_main(probe=good_system())[0], 2)

    def test_output_file(self):
        target = self.outside / "report.json"
        code, out, _ = run_main("-o", str(target), probe=good_system())
        self.assertEqual((code, out), (0, ""))
        self.assertEqual(stat.S_IMODE(target.stat().st_mode), 0o600)
        self.assertEqual(json.loads(target.read_text())["schema"], 1)
        link = self.outside / "link.json"
        os.symlink(self.outside / "elsewhere.json", link)
        self.assertEqual(run_main("-o", str(link), probe=good_system())[0], 2)
        self.assertFalse((self.outside / "elsewhere.json").exists())
        self.assertEqual(run_main("-o", str(self.outside), probe=good_system())[0], 2)
        self.assertEqual(
            run_main("-o", str(self.outside / "no/such/dir/x"), probe=good_system())[0], 2
        )

    def test_a_root_folder_is_read_as_the_computer(self):
        build_tree(self.root)
        code, out, _ = run_main(
            "--root", str(self.root), "--only", "disk_encryption,tpm_unlock,selinux"
        )
        self.assertEqual(code, 0)
        self.assertEqual([c["status"] for c in json.loads(out)["checks"]], ["pass"] * 3)

    def test_as_a_program(self):
        build_tree(self.root)
        done = subprocess.run(
            [
                sys.executable,
                str(SOURCE),
                "--root",
                str(self.root),
                "--only",
                "secure_boot,selinux",
                "--format",
                "text",
            ],
            capture_output=True,
            text=True,
            timeout=60,
            env={"PATH": os.environ.get("PATH", ""), "PYTHONDONTWRITEBYTECODE": "1"},
            check=False,
        )
        self.assertEqual((done.returncode, done.stderr), (0, ""))
        self.assertIn("PASS  secure_boot: Secure Boot is on.", done.stdout)


# --- languages --------------------------------------------------------------------------

# One real sentence in each language, for the placeholders of a catalogue.
DAYS = {
    "uk": "Останнє оновлення було {days} дн. тому; ліміт — {limit} дн.",
    "en": "The last update was {days} days ago; the limit is {limit} days.",
    "es": "La última actualización fue hace {days} días; el límite es de {limit} días.",
    "pl": "Ostatnia aktualizacja była {days} dni temu; limit to {limit} dni.",
    "de": "Das letzte Update war vor {days} Tagen; das Limit beträgt {limit} Tage.",
    "fr": "La dernière mise à jour date de {days} jours ; la limite est de {limit} jours.",
    "it": "L'ultimo aggiornamento risale a {days} giorni fa; il limite è di {limit} giorni.",
    "ro": "Ultima actualizare a fost acum {days} zile; limita este de {limit} zile.",
    "cs": "Poslední aktualizace byla před {days} dny; limit je {limit} dní.",
    "lt": "Paskutinis atnaujinimas buvo prieš {days} d.; riba yra {limit} d.",
    "ca": "L'última actualització va ser fa {days} dies; el límit és de {limit} dies.",
    "ca@valencia": "L'última actualització va ser fa {days} dies; el límit és de {limit} dies.",
    "gl": "A última actualización foi hai {days} días; o límite é de {limit} días.",
    "eu": "Azken eguneraketa duela {days} egun izan zen; muga {limit} egunekoa da.",
    "pt": "A última atualização foi há {days} dias; o limite é de {limit} dias.",
}
FAIL_WORD = {
    "uk": "ПОМИЛКА", "en": "FAIL", "es": "FALLO", "pl": "BŁĄD", "de": "FEHLER", "fr": "ÉCHEC",
    "it": "ERRORE", "ro": "EȘEC", "cs": "CHYBA", "lt": "KLAIDA", "ca": "FALLADA",
    "ca@valencia": "FALLADA", "gl": "FALLO", "eu": "HUTSEGITEA", "pt": "FALHA",
}  # fmt: skip


def write_mo(path: Path, catalog: dict[str, str]) -> None:
    """A .mo file (the format msgfmt writes), so the real gettext lookup is tested."""
    catalog = {"": "Content-Type: text/plain; charset=UTF-8\n", **catalog}
    keys = sorted(catalog)
    ids = strs = b""
    offsets = []
    for key in keys:
        kb, vb = key.encode(), catalog[key].encode()
        offsets.append((len(ids), len(kb), len(strs), len(vb)))
        ids += kb + b"\0"
        strs += vb + b"\0"
    keystart = 7 * 4 + 16 * len(keys)
    valuestart = keystart + len(ids)
    koffsets, voffsets = [], []
    for o1, l1, o2, l2 in offsets:
        koffsets += [l1, o1 + keystart]
        voffsets += [l2, o2 + valuestart]
    data = struct.pack("Iiiiiii", 0x950412DE, 0, len(keys), 7 * 4, 7 * 4 + len(keys) * 8, 0, 0)
    data += struct.pack(f"{len(koffsets)}i", *koffsets) + struct.pack(
        f"{len(voffsets)}i", *voffsets
    )
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data + ids + strs)


class Languages(Tmp):
    def catalog_for(self, lang: str) -> dict[str, str]:
        catalog = {m: f"[{lang}] {m}" for m in msgids_of_source()}
        catalog["The last update was {days} days ago; the limit is {limit} days."] = DAYS[lang]
        catalog["FAIL"] = FAIL_WORD[lang]
        return catalog

    def install(self, lang: str, catalog: dict[str, str] | None = None) -> str:
        localedir = self.outside / "locale"
        write_mo(
            localedir / lang / "LC_MESSAGES" / f"{vc.DOMAIN}.mo", catalog or self.catalog_for(lang)
        )
        return str(localedir)

    def stale_probe(self):
        return good_system().variant(
            mtimes={vc.RPM_DBS[0]: NOW - 45 * DAY}, drop=(vc.ZYPP_HISTORY,)
        )

    def test_the_fifteen_languages_are_those_of_the_plan(self):
        self.assertEqual(vc.LANGUAGES, LANGS)
        self.assertEqual(len(set(LANGS)), 15)
        for lang in LANGS:
            self.assertRegex(lang, vc.LANG)

    def test_text_in_every_language_through_the_real_gettext_lookup(self):
        report = vc.collect(self.stale_probe())
        for lang in LANGS:
            localedir = self.install(lang)
            code, out, err = run_main(
                "--format",
                "text",
                "--lang",
                lang,
                "--localedir",
                localedir,
                probe=self.stale_probe(),
            )
            self.assertEqual((code, err), (1, ""), lang)
            self.assertIn(FAIL_WORD[lang], out, lang)
            self.assertIn(DAYS[lang].format(days=45, limit=30), out, lang)
            self.assertIn(f"[{lang}] ", out, lang)
            self.assertNotIn("{", out, lang)
        self.assertEqual(vc.render_json(report), vc.render_json(vc.collect(self.stale_probe())))

    def test_json_is_english_in_every_language(self):
        english = vc.render_json(vc.collect(self.stale_probe()))
        for lang in LANGS:
            localedir = self.install(lang)
            code, out, _ = run_main(
                "--lang", lang, "--localedir", localedir, probe=self.stale_probe()
            )
            self.assertEqual(out, english, lang)
            self.assertNotIn(f"[{lang}]", out)

    def test_without_a_catalogue_the_english_key_is_shown(self):
        code, out, _ = run_main(
            "--format",
            "text",
            "--lang",
            "uk",
            "--localedir",
            str(self.outside / "none"),
            probe=self.stale_probe(),
        )
        self.assertIn(
            "FAIL  update_age: The last update was 45 days ago; the limit is 30 days.", out
        )

    def test_a_broken_placeholder_in_a_translation_falls_back_to_english(self):
        key = "The last update was {days} days ago; the limit is {limit} days."
        for broken in (
            "{dies} {limit}",
            "{0} {1}",
            "{days",
            "{days!x}",
            "{days.__class__}",
            "{} {}",
            "}{",
            "{limit} {unknown}",
        ):
            localedir = self.install("ca", {key: broken})
            code, out, _ = run_main(
                "--format",
                "text",
                "--lang",
                "ca",
                "--localedir",
                localedir,
                probe=self.stale_probe(),
            )
            self.assertIn("update_age: " + key.format(days=45, limit=30), out, broken)

    def test_control_and_direction_characters_in_a_translation_are_removed(self):
        key = "The last update was {days} days ago; the limit is {limit} days."
        evil = "\u202e{days}\x1b[31m \u0000 days\u2028{limit}\u200b"
        localedir = self.install("de", {key: evil, "FAIL": "\x1b[1mFEHLER\u202e"})
        _, out, _ = run_main(
            "--format", "text", "--lang", "de", "--localedir", localedir, probe=self.stale_probe()
        )
        for char in ("\u202e", "\x1b", "\0", "\u2028", "\u200b"):
            self.assertNotIn(char, out)
        self.assertIn("45", out)
        self.assertIn("FEHLER", out)

    def test_every_result_of_every_language_has_its_numbers(self):
        for lang in LANGS:
            tr = vc.Translator(lang, self.install(lang))
            r = vc.Result(
                "x",
                vc.FAIL,
                "c",
                "The last update was {days} days ago; the limit is {limit} days.",
                {"days": 7, "limit": 3},
            )
            self.assertEqual(r.text(tr), DAYS[lang].format(days=7, limit=3))

    def test_a_catalogue_of_another_language_is_not_used(self):
        localedir = self.install("pl")
        _, out, _ = run_main(
            "--format", "text", "--lang", "cs", "--localedir", localedir, probe=self.stale_probe()
        )
        self.assertNotIn("[pl]", out)
        self.assertNotIn(FAIL_WORD["pl"], out)

    def test_text_output_in_english_by_default(self):
        _, out, _ = run_main("--format", "text", probe=good_system())
        self.assertIn(
            "PASS  disk_encryption: The root file system is on a LUKS-encrypted device.", out
        )
        self.assertIn("14 passed, 0 failed, 0 unknown", out)


class MarkedStrings(unittest.TestCase):
    def test_every_sentence_is_marked_and_has_its_placeholders(self):
        for msgid in msgids_of_source():
            self.assertTrue(msgid.isascii(), msgid)
            self.assertLess(len(msgid), 120, msgid)
            for name in re.findall(r"\{(\w*)\}", msgid):
                self.assertTrue(name.isidentifier(), msgid)
            self.assertEqual(msgid.count("{"), msgid.count("}"), msgid)

    def test_clean_removes_controls(self):
        self.assertEqual(vc.clean(" a\x00b\u202ec\x1b[0m\n"), "a b c [0m")


if __name__ == "__main__":
    unittest.main()
