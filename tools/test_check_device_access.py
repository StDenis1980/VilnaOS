#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Tests for tools/check_device_access.py. All users and device listings are invented.

The tests never open the real /dev. Strings such as "/dev/sda" are only data
inside the fixture.
"""

from __future__ import annotations

import contextlib
import copy
import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.dont_write_bytecode = True
ROOT = Path(__file__).resolve().parent.parent
TOOLS = ROOT / "tools"
sys.path.insert(0, str(TOOLS))

import check_device_access as cd  # noqa: E402


def dev(path: str, group: str = "disk", mode: str = "0660", **extra: object) -> dict:
    return {"path": path, "mode": mode, "owner": "root", "group": group, **extra}


BASE = {
    "user": {"name": "mira", "uid": 1001, "primary_group": "users"},
    "groups": (
        "root:x:0:\ndisk:x:6:\nlp:x:7:\nwheel:x:10:adminer\n"
        "audio:x:17:\nvideo:x:33:\nusers:x:100:\n"
    ),
    "devices": [
        dev("/dev/video0", "video"),
        dev("/dev/snd/controlC0", "audio"),
        dev("/dev/usb/lp0", "lp"),
        dev("/dev/sda"),
    ],
    "udev": ('SUBSYSTEM=="video4linux|sound", TAG+="uaccess"\nKERNEL=="lp*", TAG+="uaccess"\n'),
    "logind": {"user": "mira", "seat": "seat0", "active": True, "remote": False},
}


def data() -> dict:
    return copy.deepcopy(BASE)


def device(d: dict, path: str) -> dict:
    return next(item for item in d["devices"] if item["path"] == path)


def join(d: dict, *groups: str) -> None:
    lines = []
    for line in d["groups"].splitlines():
        fields = line.split(":")
        if fields[0] in groups:
            fields[3] = ",".join(x for x in (fields[3], "mira") if x)
        lines.append(":".join(fields))
    d["groups"] = "\n".join(lines) + "\n"


def problems(d: dict) -> set[tuple[str, str]]:
    return {(f.category, f.code) for f in cd.evaluate(d).findings if not f.warning}


class AccessTests(unittest.TestCase):
    def setUp(self) -> None:
        self.d = data()

    def test_active_local_user_gets_uaccess(self) -> None:
        self.assertEqual(problems(self.d), set())

    def test_default_listing_fixture(self) -> None:
        fixture = json.loads((ROOT / cd.DEFAULT_FILE).read_text(encoding="utf-8"))
        self.assertEqual(problems(fixture), set())
        self.assertEqual(len(cd.parse_devices(fixture["devices"])), 11)

    def test_sessions_without_seat_access(self) -> None:
        changes = [
            {"active": False},
            {"remote": True},
            {"seat": None},
            {"seat": ""},
            {"user": "another"},
        ]
        for change in changes:
            with self.subTest(change=change):
                d = data()
                d["logind"].update(change)
                self.assertEqual(
                    problems(d),
                    {("camera", "denied"), ("sound", "denied"), ("printing", "no_print")},
                )

    def test_missing_logind_does_not_grant_uaccess(self) -> None:
        del self.d["logind"]
        self.assertIn(("camera", "denied"), problems(self.d))

    def test_groups_grant_access_without_logind(self) -> None:
        del self.d["logind"]
        join(self.d, "video", "audio", "lp")
        self.assertEqual(problems(self.d), set())

    def test_primary_group_grants_access(self) -> None:
        self.d["udev"] = ""
        self.assertIn(("camera", "denied"), problems(self.d))
        self.d["user"]["primary_group"] = "video"
        self.assertNotIn(("camera", "denied"), problems(self.d))

    def test_numeric_group_and_owner(self) -> None:
        self.d["udev"] = ""
        join(self.d, "video")
        cam = device(self.d, "/dev/video0")
        cam["group"] = "33"
        self.assertNotIn(("camera", "denied"), problems(self.d))
        cam.update(owner="1001", group="root", mode="0600")
        self.assertNotIn(("camera", "denied"), problems(self.d))

    def test_read_only_or_write_only_camera_fails(self) -> None:
        self.d["udev"] = ""
        for mode in ("0600", "0640", "0664", "0604", "0602"):
            with self.subTest(mode=mode):
                device(self.d, "/dev/video0")["mode"] = mode
                self.assertIn(("camera", "denied"), problems(self.d))
        device(self.d, "/dev/video0")["mode"] = "0666"
        self.assertNotIn(("camera", "denied"), problems(self.d))

    def test_owner_and_group_bits_take_precedence(self) -> None:
        # POSIX uses only the first matching class; other bits do not add access.
        d = data()
        d["udev"] = ""
        disk = device(d, "/dev/sda")
        disk.update(group="users", mode="0604")
        found = problems(d)
        self.assertNotIn(("disk", "disk_access"), found)
        self.assertIn(("disk", "disk_world"), found)

    def test_every_raw_disk_family_is_protected(self) -> None:
        disks = [
            "/dev/sda",
            "/dev/sdb12",
            "/dev/nvme0n1",
            "/dev/nvme0n1p1",
            "/dev/mmcblk0",
            "/dev/mmcblk0p2",
            "/dev/dm-0",
            "/dev/loop0",
        ]
        for path in disks:
            for mode in ("0664", "0662", "0666", "0604", "0600"):
                with self.subTest(path=path, mode=mode):
                    d = data()
                    d["devices"][-1] = dev(path, mode=mode)
                    found = {code for cat, code in problems(d) if cat == "disk"}
                    self.assertEqual(
                        found, set() if mode == "0600" else {"disk_access", "disk_world"}
                    )

    def test_disk_group_is_forbidden(self) -> None:
        join(self.d, "disk")
        self.assertIn(("disk", "disk_group"), problems(self.d))
        self.assertIn(("disk", "disk_access"), problems(self.d))
        d = data()
        d["user"]["primary_group"] = "6"
        self.assertIn(("disk", "disk_group"), problems(d))

    def test_disk_uaccess_is_forbidden_even_without_session(self) -> None:
        self.d["udev"] += 'SUBSYSTEM=="block", TAG+="uaccess"\n'
        del self.d["logind"]
        self.assertIn(("disk", "disk_tag"), problems(self.d))
        self.assertNotIn(("disk", "disk_access"), problems(self.d))

    def test_user_owned_disk_is_forbidden(self) -> None:
        device(self.d, "/dev/sda").update(owner="mira", mode="0000")
        self.assertIn(("disk", "disk_owner"), problems(self.d))

    def test_udev_can_open_a_disk(self) -> None:
        for assignment in ('MODE="0666"', 'GROUP="users"', 'OWNER="mira"'):
            with self.subTest(assignment=assignment):
                d = data()
                d["udev"] += f'KERNEL=="sd*", {assignment}\n'
                self.assertIn(("disk", "disk_access"), problems(d))

    def test_other_block_devices_are_protected(self) -> None:
        self.d["devices"].append(dev("/dev/vda", mode="0666", type="block"))
        self.assertIn(("disk", "disk_access"), problems(self.d))

    def test_loop_control_is_a_character_device(self) -> None:
        self.d["devices"].append(dev("/dev/loop-control", mode="0600"))
        self.assertEqual(problems(self.d), set())

    def test_unrelated_devices_are_ignored(self) -> None:
        for path in ("/dev/null", "/dev/tty0", "/dev/input/event0", "/dev/video", "/dev/lpt"):
            with self.subTest(path=path):
                self.assertIsNone(cd.category(path))
        self.d["devices"].append(dev("/dev/null", "root", "0666"))
        self.assertEqual(problems(self.d), set())

    def test_administrator_is_reported(self) -> None:
        for user in (
            "root",
            {"name": "mira", "uid": 0},
            {"name": "mira", "primary_group": "wheel"},
            {"name": "mira", "primary_group": "sudo"},
            {"name": "mira", "primary_group": "admin"},
        ):
            with self.subTest(user=user):
                d = data()
                d["user"] = user
                self.assertIn(("user", "admin"), problems(d))

    def test_similar_user_name_does_not_inherit_groups(self) -> None:
        self.d["groups"] = self.d["groups"].replace("disk:x:6:", "disk:x:6:mira2")
        self.assertEqual(problems(self.d), set())

    def test_missing_categories_fail(self) -> None:
        for path, expected in (
            ("/dev/video0", ("camera", "missing")),
            ("/dev/snd/controlC0", ("sound", "missing")),
            ("/dev/sda", ("disk", "missing")),
            ("/dev/usb/lp0", ("printing", "no_print")),
        ):
            with self.subTest(path=path):
                d = data()
                d["devices"] = [x for x in d["devices"] if x["path"] != path]
                self.assertEqual(problems(d), {expected})

    def test_wrong_device_type(self) -> None:
        device(self.d, "/dev/video0")["type"] = "block"
        device(self.d, "/dev/sda")["type"] = "char"
        found = problems(self.d)
        self.assertIn(("camera", "wrong_type"), found)
        self.assertIn(("disk", "wrong_type"), found)


class PrintingTests(unittest.TestCase):
    def setUp(self) -> None:
        self.d = data()
        del self.d["logind"]

    def printed(self) -> bool:
        return ("printing", "no_print") not in problems(self.d)

    def test_cups(self) -> None:
        cases = [
            ({"enabled": True}, True),
            ({"enabled": False}, False),
            ({"enabled": True, "allowed_users": ["mira"]}, True),
            ({"enabled": True, "allowed_users": ["@users"]}, True),
            ({"enabled": True, "allowed_users": ["another"]}, False),
            ({"enabled": True, "denied_users": ["mira"]}, False),
            ({"enabled": True, "denied_users": ["@users"]}, False),
        ]
        for cups, expected in cases:
            with self.subTest(cups=cups):
                self.d["cups"] = cups
                self.assertEqual(self.printed(), expected)

    def test_direct_printers_through_lp(self) -> None:
        for path in ("/dev/lp0", "/dev/usb/lp0"):
            with self.subTest(path=path):
                self.d["devices"][2] = dev(path, "lp")
                self.assertFalse(self.printed())
        join(self.d, "lp")
        self.assertTrue(self.printed())

    def test_lp_group_without_printer_device(self) -> None:
        self.d["devices"] = [x for x in self.d["devices"] if x["path"] != "/dev/usb/lp0"]
        self.assertFalse(self.printed())
        join(self.d, "lp")
        self.assertTrue(self.printed())

    def test_lp_group_does_not_override_closed_printer(self) -> None:
        join(self.d, "lp")
        device(self.d, "/dev/usb/lp0")["mode"] = "0600"
        self.assertFalse(self.printed())


class UdevTests(unittest.TestCase):
    def tags(self, rules: object, path: str = "/dev/sda") -> set[str]:
        d = cd.parse_devices([dev(path), dev("/dev/sda1")])[0]
        cd.apply_udev(d, cd.parse_udev(rules), None)
        return d.tags

    def test_add_and_remove_tags(self) -> None:
        rules = 'KERNEL=="sda", TAG+="uaccess"\nKERNEL=="sda", TAG-="uaccess"\n'
        self.assertEqual(self.tags(rules), set())

    def test_later_rules_win_unless_final(self) -> None:
        for first, expected in (('MODE="0660"', 0o666), ('MODE:="0660"', 0o660)):
            with self.subTest(first=first):
                d = cd.parse_devices([dev("/dev/sda")])[0]
                cd.apply_udev(d, cd.parse_udev(f'{first}\nMODE="0666"\n'), None)
                self.assertEqual(d.mode, expected)

    def test_goto_and_continuation(self) -> None:
        rules = (
            'SUBSYSTEM=="block", \\\n'
            '  GOTO="skip"\n'
            'TAG+="uaccess"\n'
            'LABEL="skip"\n'
            'ENV{DEVTYPE}=="disk", TAG+="whole"\n'
            'ACTION=="remove", TAG+="removed"\n'
        )
        self.assertEqual(self.tags(rules), {"whole"})

    def test_multiple_files_have_separate_labels(self) -> None:
        one = 'GOTO="end"\nLABEL="end"\nTAG+="first"\n'
        self.assertEqual(self.tags([one, one.replace("first", "second")]), {"first", "second"})

    def test_last_rule(self) -> None:
        rules = ['OPTIONS="last_rule"', 'TAG+="uaccess"']
        self.assertEqual(self.tags(rules), set())

    def test_negated_and_alternative_matches(self) -> None:
        rules = (
            'KERNEL!="sd*", TAG+="not-sd"\n'
            'KERNEL=="nvme*|sd[a-z]", TAG+="matched"\n'
            'ENV{DEVNAME}=="/dev/sda", TAG+="named"\n'
        )
        self.assertEqual(self.tags(rules), {"matched", "named"})

    def test_unknown_condition_is_a_problem(self) -> None:
        d = data()
        d["udev"] += 'ATTR{example}=="1", TAG+="uaccess"\n'
        self.assertIn(("disk", "uncertain"), problems(d))

    def test_unknown_condition_on_other_subsystem_is_ignored(self) -> None:
        d = data()
        d["udev"] += 'SUBSYSTEM=="net", ATTR{example}=="1", TAG+="uaccess"\n'
        self.assertEqual(problems(d), set())

    def test_supplied_environment_resolves_condition(self) -> None:
        d = data()
        d["udev"] = 'ENV{EXAMPLE}=="yes", TAG+="uaccess"\n'
        for item in d["devices"]:
            item["env"] = {"EXAMPLE": "no" if item["path"] == "/dev/sda" else "yes"}
        self.assertEqual(problems(d), set())

    def test_substitution_is_uncertain(self) -> None:
        d = data()
        d["udev"] += 'KERNEL=="sda", OWNER="%k"\n'
        self.assertIn(("disk", "uncertain"), problems(d))

    def test_unknown_condition_invalidates_changed_environment(self) -> None:
        d = data()
        d["udev"] += (
            'ENV{EXAMPLE}="no"\n'
            'ATTR{example}=="1", ENV{EXAMPLE}="yes"\n'
            'ENV{EXAMPLE}=="yes", KERNEL=="sda", MODE="0666"\n'
        )
        self.assertEqual(problems(d), {("disk", "uncertain")})

    def test_external_program_is_only_a_warning(self) -> None:
        d = data()
        d["udev"] += 'KERNEL=="sda", RUN+="/usr/bin/example"\n'
        result = cd.evaluate(d)
        self.assertEqual([(f.code, f.warning) for f in result.findings], [("external", True)])

    def test_invalid_rules(self) -> None:
        for rules in (
            "not a rule",
            'KERNEL=="sda',
            'GOTO="missing"',
            'LABEL="a"\nGOTO="a"',
            'LABEL="a"\nLABEL="a"',
            'KERNEL=="sda", \\',
            12,
        ):
            with self.subTest(rules=rules), self.assertRaises(cd.InputError):
                cd.parse_udev(rules)


class ListingAndAclTests(unittest.TestCase):
    def listing(self) -> str:
        return (
            "/dev:\n"
            "total 0\n"
            "drwxr-xr-x 2 root root 80 2027-01-01 12:00 snd\n"
            "lrwxrwxrwx 1 root root  3 2027-01-01 12:00 alias -> sda\n"
            "crw-rw----. 1 root video 81, 0 Jan  1  2027 video0\n"
            "brw-rw----+ 1 root disk 8, 0 2027-01-01 12:00:01 sda\n"
            "/dev/snd:\n"
            "crw-rw---- 1 root audio 116, 6 Jan 1 12:00 controlC0\n"
        )

    def test_parse_recursive_listing(self) -> None:
        parsed = cd.parse_devices(self.listing())
        self.assertEqual(
            [(d.path, d.kind, d.mode, d.acl_marker) for d in parsed],
            [
                ("/dev/video0", "char", 0o660, False),
                ("/dev/sda", "block", 0o660, True),
                ("/dev/snd/controlC0", "char", 0o660, False),
            ],
        )

    def test_acl_marker_requires_details(self) -> None:
        d = data()
        d["devices"] = self.listing()
        d["cups"] = {"enabled": True}
        self.assertEqual(problems(d), {("disk", "unknown_acl")})
        d["acls"] = {"/dev/sda": {"users": {"another": "rw-"}}}
        self.assertEqual(problems(d), set())
        d["acls"] = {"/dev/sda": {"users": {"mira": "r--"}}}
        self.assertEqual(problems(d), {("disk", "disk_access")})
        d["acls"] = {"/dev/sda": {"users": {"mira": "rw-"}, "mask": "---"}}
        self.assertEqual(problems(d), set())
        d["acls"] = {"/dev/sda": {"groups": {"users": "-w-"}}}
        self.assertEqual(problems(d), {("disk", "disk_access")})

    def test_relevant_symlink_is_not_followed(self) -> None:
        d = data()
        d["devices"] = self.listing().replace("alias -> sda", "video1 -> video0")
        self.assertIn(("camera", "wrong_type"), problems(d))

    def test_invalid_listing(self) -> None:
        for line in (
            "garbage",
            "crw-rw---- 1 root root 1, 3 1 січ 12:00 null",
            "crw-rw---- 1 root root 1, 3 Jan 1 12:00 /etc/example",
        ):
            with self.subTest(line=line), self.assertRaises(cd.InputError):
                cd.parse_devices(line)


class ValidationTests(unittest.TestCase):
    def test_invalid_data(self) -> None:
        cases: list[tuple[str, object]] = [
            ("user", None),
            ("user", {"name": "mira", "uid": True}),
            ("user", {"name": "mira", "uid": -1}),
            ("groups", "broken"),
            ("groups", "disk:x:6:\ndisk:x:7:\n"),
            ("groups", "disk:x:6:\nother:x:6:\n"),
            ("devices", {}),
            ("devices", [dev("/dev/../sda")]),
            ("devices", [dev("/dev/sda"), dev("sda")]),
            ("devices", [dev("/dev/sda", mode=660)]),  # type: ignore[arg-type]
            ("devices", [dev("/dev/sda", mode="0899")]),
            ("devices", [dev("/dev/sda", unexpected=1)]),
            ("logind", {"user": "mira", "seat": "seat0", "active": "yes"}),
            ("cups", {"enabled": 1}),
            ("cups", {"enabled": True, "allowed_users": "*"}),
            ("acls", {"/dev/sdb": {}}),
            ("acls", {"/dev/sda": {"users": {"mira": "full"}}}),
            ("unknown", 1),
        ]
        for key, value in cases:
            with self.subTest(key=key, value=value), self.assertRaises(cd.InputError):
                d = data()
                d[key] = value
                cd.evaluate(d)

    def test_missing_field(self) -> None:
        d = data()
        del d["udev"]
        with self.assertRaises(cd.InputError):
            cd.evaluate(d)

    def test_count_limits(self) -> None:
        with mock.patch.object(cd, "MAX_STEPS", 1), self.assertRaises(cd.InputError):
            cd.evaluate(data())
        with mock.patch.object(cd, "MAX_DEVICES", 1), self.assertRaises(cd.InputError):
            cd.evaluate(data())
        with mock.patch.object(cd, "MAX_RULES", 1), self.assertRaises(cd.InputError):
            cd.evaluate(data())
        with mock.patch.object(cd, "MAX_GROUPS", 1), self.assertRaises(cd.InputError):
            cd.evaluate(data())


class CliTests(unittest.TestCase):
    def setUp(self) -> None:
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.dir = Path(temp.name)
        env = mock.patch.dict(os.environ, {}, clear=False)
        env.start()
        self.addCleanup(env.stop)
        os.environ.pop(cd.ENABLE_ENV, None)

    def write(self, content: object, filename: str = "snapshot.json") -> Path:
        path = self.dir / filename
        if isinstance(content, bytes):
            path.write_bytes(content)
        elif isinstance(content, str):
            path.write_text(content, encoding="utf-8")
        else:
            path.write_text(json.dumps(content), encoding="utf-8")
        return path

    def run_cli(self, *args: str) -> tuple[int, str, str]:
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = cd.main(list(args))
        return code, out.getvalue(), err.getvalue()

    def test_off_by_default_reads_nothing(self) -> None:
        with mock.patch.object(cd.common, "read_file") as reader:
            for value in (None, "0", "true"):
                if value is not None:
                    os.environ[cd.ENABLE_ENV] = value
                code, out, err = self.run_cli("--lang", "en")
                self.assertEqual(code, 2)
                self.assertEqual(out, "")
                self.assertIn("is off", err)
            reader.assert_not_called()

    def test_enable_by_environment(self) -> None:
        os.environ[cd.ENABLE_ENV] = "1"
        code, _, _ = self.run_cli(str(self.write(data())))
        self.assertEqual(code, 0)

    def test_languages(self) -> None:
        d = data()
        join(d, "disk")
        path = str(self.write(d))
        expected = {
            "uk": "Користувач належить до групи disk.",
            "en": "The user belongs to the disk group.",
            "es": "El usuario pertenece al grupo disk.",
        }
        for lang, message in expected.items():
            with self.subTest(lang=lang):
                code, out, _ = self.run_cli("--enable", "--lang", lang, path)
                self.assertEqual(code, 1)
                self.assertIn(message, out)
                code, out, _ = self.run_cli("--enable", "--json", "--lang", lang, path)
                self.assertEqual(code, 1)
                self.assertIn(message, [f["message"] for f in json.loads(out)["findings"][lang]])
        code, out, _ = self.run_cli("--enable", path)
        self.assertEqual(code, 1)
        for message in expected.values():
            self.assertIn(message, out)

    def test_root_and_default_path(self) -> None:
        target = self.dir / cd.DEFAULT_FILE
        target.parent.mkdir(parents=True)
        self.write(data(), cd.DEFAULT_FILE)
        self.assertEqual(self.run_cli("--enable", "--root", str(self.dir))[0], 0)
        self.assertEqual(
            self.run_cli("--enable", "--root", str(self.dir), "--path", cd.DEFAULT_FILE)[0], 0
        )

    def test_bad_inputs_exit_2(self) -> None:
        contents: list[object] = [
            b"\xff\xfe",
            b"\x00",
            "{",
            "[]",
            '{"user": "a", "user": "b"}',
            "NaN",
            "[" * 5000 + "]" * 5000,
            b" " * (cd.MAX_FILE_BYTES + 1),
        ]
        for content in contents:
            with self.subTest(content=str(content)[:30]):
                code, _, err = self.run_cli("--enable", "--lang", "es", str(self.write(content)))
                self.assertEqual(code, 2)
                self.assertIn("No se pueden comprobar", err)

    def test_missing_symlink_and_directory(self) -> None:
        real = self.write(data())
        link = self.dir / "link.json"
        link.symlink_to(real)
        for path in (self.dir / "missing.json", link, self.dir):
            with self.subTest(path=path.name):
                self.assertEqual(self.run_cli("--enable", str(path))[0], 2)

    def test_fifo_is_rejected(self) -> None:
        fifo = self.dir / "fifo"
        os.mkfifo(fifo)
        self.assertEqual(self.run_cli("--enable", str(fifo))[0], 2)

    def test_system_paths_are_rejected_before_reading(self) -> None:
        with mock.patch.object(cd.common, "read_file") as reader:
            for path in ("/dev/null", "/dev/sda", "/proc/self/status", "/sys/dev", "/etc/group"):
                with self.subTest(path=path):
                    self.assertEqual(self.run_cli("--enable", path)[0], 2)
            reader.assert_not_called()

    def test_only_the_fixture_is_opened(self) -> None:
        path = self.write(data())
        opened = os.open
        seen: list[str] = []

        def record(file, flags, *args, **kwargs):  # type: ignore[no-untyped-def]
            seen.append(os.fspath(file))
            return opened(file, flags, *args, **kwargs)

        with mock.patch("os.open", side_effect=record):
            self.assertEqual(self.run_cli("--enable", str(path))[0], 0)
        self.assertEqual(seen, [str(path)])

    def test_bad_arguments(self) -> None:
        for args in (
            ["--enable", "a", "b"],
            ["--enable", "--path", "a", "b"],
            ["--enable", "--lang", "fr"],
        ):
            with self.subTest(args=args):
                self.assertEqual(self.run_cli(*args)[0], 2)

    def test_json_error(self) -> None:
        code, out, _ = self.run_cli("--enable", "--json", str(self.dir / "missing"))
        self.assertEqual(code, 2)
        self.assertEqual(json.loads(out)["exit_code"], 2)

    def test_script_exit_codes(self) -> None:
        path = self.write(data())
        result = subprocess.run(
            [sys.executable, str(TOOLS / "check_device_access.py"), "--enable", str(path)],
            capture_output=True,
            text=True,
            timeout=30,
            check=False,
        )
        self.assertEqual(result.returncode, 0, result.stderr)


if __name__ == "__main__":
    unittest.main()
