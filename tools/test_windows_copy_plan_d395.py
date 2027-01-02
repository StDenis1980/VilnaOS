#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Tests for tools/windows_copy_plan.py (D395). Invented data and temporary folders only."""

from __future__ import annotations

import ast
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

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE.parent / "windisk" / "src"))
sys.dont_write_bytecode = True

import windows_copy_plan as cp  # noqa: E402
import windows_disk_inventory as wdi  # noqa: E402
from vilna_windisk import scan as windisk  # noqa: E402

TOOL = HERE / "windows_copy_plan.py"
BIG = 10 * 1024**3


def entry(
    path: str,
    size: int = 10,
    kind: str = "file",
    attrs: int | None = 0x20,
    cloud: str | None = None,
    readable: bool = True,
) -> dict:
    return {
        "path": path,
        "type": kind,
        "bytes": size if kind == "file" else None,
        "attributes": attrs,
        "cloud": cloud,
        "readable": readable,
    }


def inventory(
    entries: list[dict] | None = None,
    profiles: tuple[str, ...] = ("Mira",),
    cloud: bool = True,
    groups: list[dict] | None = None,
) -> dict:
    """Invented inventory in the schema of tools/windows_disk_inventory.py."""
    inv = wdi.Inventory(profiles=len(profiles))
    if cloud:
        inv.cloud = wdi.CloudReport()
    groups = groups or []
    for e in entries or []:
        if e["type"] == "file":
            inv.categories[wdi.category_of(e["path"].rsplit("/", 1)[-1])].add(e["bytes"])
    for g in groups:
        if g["type"] == "file":
            c = inv.categories["other"]
            c.files += g["count"]
            c.size += g["bytes"]
    with tempfile.TemporaryDirectory() as tmp:
        d = wdi.as_dict(inv, Path(tmp), mountinfo=str(Path(tmp) / "no-mountinfo"))
    if entries is not None:
        d["details"] = {
            "version": 1,
            "profiles": list(profiles),
            "entries": copy.deepcopy(entries),
            "groups": copy.deepcopy(groups),
            "truncated": False,
        }
    return json.loads(json.dumps(d))


def planned(entries: list[dict], **kw) -> dict:
    d = inventory(entries)
    return cp.build_plan(d, kw.pop("free_bytes", BIG), **kw)


def summary(categories: dict[str, tuple[int, int]], **kw) -> dict:
    d = inventory(None, **kw)
    for c, (n, b) in categories.items():
        d["categories"][c] = {"files": n, "bytes": b}
    return d


class Detailed(unittest.TestCase):
    def assert_skipped(self, e: dict, reason: str, **kw) -> None:
        p = planned([e], **kw)
        self.assertEqual(p["copy"], [])
        self.assertEqual([x["reason"] for x in p["not_copied_items"]], [reason])
        self.assertEqual(p["space"]["content_bytes"], 0)

    def test_known_folders(self) -> None:
        folders = ["Documents", "Pictures", "Music", "Videos", "Desktop", "Downloads"]
        p = planned([entry(f"Users/Mira/{f}/sub/a.bin", 100) for f in folders])
        self.assertEqual(p["status"], "ready")
        self.assertEqual(p["mode"], "detailed")
        self.assertFalse(p["copy_performed"])
        self.assertEqual(
            {c["category"]: c["target"] for c in p["categories"]},
            {f: f"~/From Windows/{f}" for f in folders},
        )
        for c in p["copy"]:
            self.assertTrue(c["target"].endswith("/sub/a.bin"))
        self.assertEqual(p["space"]["content_bytes"], 600)
        self.assertEqual(p["space"]["estimated_disk_bytes"], 6 * 4096)

    def test_case_insensitive_folders(self) -> None:
        p = planned([entry("USERS/Mira/dOcUmEnTs/Letter.TXT")])
        self.assertEqual(p["copy"][0]["target"], "~/From Windows/Documents/Letter.TXT")

    def test_legacy_folder_names(self) -> None:
        p = planned([entry("Users/Mira/My Documents/a.txt")])
        self.assertEqual(p["copy"][0]["target"], "~/From Windows/Documents/a.txt")

    def test_onedrive_moved_folders(self) -> None:
        es = [
            entry("Users/Mira/OneDrive/Documents/a.txt"),
            entry("Users/Mira/OneDrive - Example/Робочий стіл/b.txt"),
            entry("Users/Mira/OneDrive/Imágenes/c.jpg"),
            entry("Users/Mira/Dropbox/notes.txt"),
            entry("Users/Mira/Documents/a.txt"),
        ]
        p = planned(es)
        self.assertEqual(
            {x["source"]: x["target"] for x in p["copy"]},
            {
                es[0]["path"]: "~/From Windows/Documents/OneDrive/a.txt",
                es[1]["path"]: "~/From Windows/Desktop/OneDrive - Example/b.txt",
                es[2]["path"]: "~/From Windows/Pictures/OneDrive/c.jpg",
                es[3]["path"]: "~/From Windows/Cloud/Dropbox/notes.txt",
                es[4]["path"]: "~/From Windows/Documents/a.txt",
            },
        )

    def test_other_archives_public_and_disk(self) -> None:
        p = planned(
            [
                entry("Users/Mira/loose.txt"),
                entry("Users/Mira/backup.zip"),
                entry("Users/Public/Pictures/p.jpg"),
                entry("Projects/plan.txt"),
            ]
        )
        got = {x["source"]: x["target"] for x in p["copy"]}
        self.assertEqual(got["Users/Mira/loose.txt"], "~/From Windows/Other/loose.txt")
        self.assertEqual(got["Users/Mira/backup.zip"], "~/From Windows/Archives/backup.zip")
        self.assertEqual(got["Users/Public/Pictures/p.jpg"], "~/From Windows/Public/Pictures/p.jpg")
        self.assertEqual(got["Projects/plan.txt"], "~/From Windows/Other/Disk/Projects/plan.txt")
        targets = {c["target"] for c in p["categories"]}
        self.assertIn("~/From Windows/Public/Pictures", targets)
        self.assertIn("~/From Windows/Other", targets)

    def test_multiple_profiles_are_separate(self) -> None:
        d = inventory(
            [entry("Users/Mira/Documents/a.txt"), entry("Users/Oleh/Documents/a.txt")],
            profiles=("Mira", "Oleh"),
        )
        p = cp.build_plan(d, BIG, target_home="/srv/target")
        self.assertEqual(
            sorted(x["target"] for x in p["copy"]),
            [
                "/srv/target/From Windows/user1/Documents/a.txt",
                "/srv/target/From Windows/user2/Documents/a.txt",
            ],
        )
        one = cp.build_plan(d, BIG, profile="user2")
        self.assertEqual([x["source"] for x in one["copy"]], ["Users/Oleh/Documents/a.txt"])
        self.assertEqual(one["copy"][0]["target"], "~/From Windows/Documents/a.txt")
        self.assertEqual(one["not_copied"][0]["reason"], "other_profile")
        with self.assertRaises(cp.PlanError):
            cp.build_plan(d, BIG, profile="user3")

    def test_location_exclusions(self) -> None:
        cases = [
            ("Windows/System32/a.txt", "system"),
            ("$Recycle.Bin/S-1/a.txt", "system"),
            ("System Volume Information/a.txt", "system"),
            ("pagefile.sys", "system"),
            ("hiberfil.sys", "system"),
            ("Users/Default/Documents/a.txt", "system"),
            ("Users/Mira/NTUSER.DAT", "system"),
            ("Users/Mira/Documents/desktop.ini", "system"),
            ("Program Files/App/readme.txt", "programs"),
            ("Program Files (x86)/App/a.txt", "programs"),
            ("ProgramData/App/a.txt", "programs"),
            ("Users/Mira/AppData/Local/x.txt", "app_data"),
            ("Users/Mira/AppData/Roaming/Mozilla/Firefox/Profiles/p/places.sqlite", "browser"),
            ("Users/Mira/AppData/Local/Google/Chrome/User Data/Default/Bookmarks", "browser"),
            ("Users/Mira/AppData/Local/Microsoft/Edge/User Data/Local State", "browser"),
            ("Games/steamapps/common/game/a.txt", "games"),
        ]
        for path, reason in cases:
            with self.subTest(path=path):
                self.assert_skipped(entry(path), reason)

    def test_grouped_exclusions(self) -> None:
        g = [
            {"reason": "system", "type": "file", "count": 7, "bytes": 700},
            {"reason": "programs", "type": "link", "count": 2, "bytes": 0},
        ]
        p = cp.build_plan(inventory([entry("Users/Mira/Documents/a.txt")], groups=g), BIG)
        got = {r["reason"]: r for r in p["not_copied"]}
        self.assertEqual((got["system"]["count"], got["system"]["known_bytes"]), (7, 700))
        self.assertEqual(got["programs"]["unknown_size"], 2)
        self.assertEqual(p["status"], "ready")

    def test_file_condition_exclusions(self) -> None:
        base = "Users/Mira/Documents/"
        cases = [
            (entry(base + "cloud.txt", cloud="certain"), "cloud_only"),
            (entry(base + "cloud2.txt", attrs=wdi.FILE_ATTRIBUTE_OFFLINE), "cloud_only"),
            (entry(base + "cloud3.txt", cloud="heuristic"), "cloud_possible"),
            (entry(base + "secret.txt", attrs=0x4000), "efs"),
            (entry(base + "hidden.txt", attrs=0x2), "hidden"),
            (entry(base + "sys.txt", attrs=0x4), "hidden"),
            (entry(base + "denied.txt", readable=False), "unreadable"),
            (entry(base + "unreadable", kind="unreadable"), "unreadable"),
            (entry(base + "link", kind="link"), "link"),
            (entry(base + "cloud", kind="cloud_link"), "cloud_folder"),
            (entry(base + "reparse", kind="reparse"), "reparse"),
            (entry(base + "pipe", kind="special"), "special"),
            (entry(base + "mount", kind="other_device"), "other_device"),
            (entry(base + "deep", kind="too_deep"), "too_deep"),
            (entry(base + "point.gdoc"), "google_link"),
            (entry(base + "setup.EXE"), "windows_program"),
            (entry(base + "bad?.txt"), "invalid_name"),
            (entry(base + "trailing."), "invalid_name"),
            (entry(base + "trailing "), "invalid_name"),
        ]
        for e, reason in cases:
            with self.subTest(path=e["path"], kind=e["type"]):
                self.assert_skipped(e, reason)

    def test_parent_folder_attributes(self) -> None:
        es = [
            entry("Users/Mira/Documents/Private", kind="dir", attrs=0x2),
            entry("Users/Mira/Documents/Private/a.txt"),
            entry("Users/Mira/Documents/Private2/b.txt"),
            entry("Users/Mira/Pictures/Vault", kind="dir", attrs=0x4000),
            entry("Users/Mira/Pictures/Vault/c.jpg"),
        ]
        p = planned(es)
        self.assertEqual([x["source"] for x in p["copy"]], ["Users/Mira/Documents/Private2/b.txt"])
        self.assertEqual(
            {x["source"]: x["reason"] for x in p["not_copied_items"]},
            {
                "Users/Mira/Documents/Private/a.txt": "hidden",
                "Users/Mira/Pictures/Vault/c.jpg": "efs",
            },
        )

    def test_optional_inclusion(self) -> None:
        es = [
            entry("Users/Mira/Downloads/setup.exe"),
            entry("Users/Mira/Documents/hidden.txt", attrs=2),
            entry("Users/Mira/Documents/secret.txt", attrs=0x4000),
            entry("Program Files/App/setup.exe"),
        ]
        p = planned(es, include_hidden=True, include_programs=True)
        self.assertEqual(
            sorted(x["source"] for x in p["copy"]),
            ["Users/Mira/Documents/hidden.txt", "Users/Mira/Downloads/setup.exe"],
        )

    def test_reserved_names(self) -> None:
        for name in (
            "CON",
            "con.txt",
            "Nul.tar.gz",
            "AUX",
            "PRN.log",
            "COM1",
            "com9.txt",
            "LPT1.doc",
            "LPT\u00b2.txt",
            "CON .txt",
        ):
            with self.subTest(name=name):
                self.assert_skipped(entry("Users/Mira/Documents/" + name), "reserved_name")
        self.assert_skipped(entry("Users/Mira/Documents/NUL/a.txt"), "reserved_name")

    def test_unsafe_paths(self) -> None:
        for path in (
            "",
            "/etc/passwd",
            "../outside.txt",
            "Users/Mira/../../x.txt",
            "Users/Mira/./x.txt",
            "Users//Mira/x.txt",
            "C:/x.txt",
            "Users\\Mira\\x.txt",
            "Users/Mira/Documents/a\nb.txt",
            "Users/Mira/Documents/\u202etxt.exe",
            "Users/Mira/Documents/\udcff.txt",
        ):
            with self.subTest(path=repr(path)):
                p = planned([entry(path)])
                self.assertEqual(p["copy"], [])
                self.assertEqual(p["not_copied_items"][0]["reason"], "unsafe_path")

    def test_long_paths(self) -> None:
        self.assertEqual(len(planned([entry("Users/Mira/Documents/" + "a" * 255)])["copy"]), 1)
        self.assert_skipped(entry("Users/Mira/Documents/" + "a" * 256), "path_too_long")
        self.assert_skipped(entry("Users/Mira/Documents/" + "я" * 128), "path_too_long")
        deep = "Users/Mira/Documents/" + "/".join(["d" * 200] * 21) + "/a.txt"
        self.assert_skipped(entry(deep), "path_too_long")
        medium = "Users/Mira/Documents/" + "/".join(["d" * 200] * 20) + "/a.txt"
        p1 = planned([entry(medium)], target_home="/h")
        self.assertEqual(len(p1["copy"]), 1)
        self.assert_skipped(entry(medium), "path_too_long", target_home="/" + "h" * 200)

    def test_collisions(self) -> None:
        es = [
            entry("Users/Mira/Documents/caf\u00e9.txt"),
            entry("Users/Mira/Documents/cafe\u0301.txt"),
            entry("Users/Mira/Documents/x"),
            entry("Users/Mira/Documents/x/y.txt"),
            entry("Users/Mira/Documents/OneDrive/z.txt"),
            entry("Users/Mira/OneDrive/Documents/z.txt"),
        ]
        p = planned(es)
        self.assertEqual(sum(r["count"] for r in p["not_copied"] if r["reason"] == "collision"), 3)
        self.assertEqual(len(p["copy"]), 3)

    def test_held_out_examples_that_must_be_copied(self) -> None:
        # Names similar to excluded ones, but ordinary personal files.
        paths = [
            "Windows backup/old letter.txt",
            "Program Files notes/list.txt",
            "Users/Mira/Documents/Console.txt",
            "Users/Mira/Documents/COM10.txt",
            "Users/Mira/Documents/auxiliary.pdf",
            "Users/Mira/Documents/LPT report.txt",
            "Users/Mira/Documents/nulled/a.txt",
            "Users/Mira/Documents/Windows/history.txt",
            "Users/Mira/Documents/Program Files/readme.txt",
            "Users/Mira/Documents/AppData/family.txt",
            "Users/Mira/Documents/desktop.ini notes.txt",
            "Users/Mira/ntuser.database.txt",
            "Users/Mira/OneDrive-old photos/a.jpg",
            "Users/Mira/Documents/report.gdoc.txt",
            "Users/Mira/Downloads/pagefile.sys.txt",
            "Users/Mira/Documents/.notes.txt",
            "Users/Mira/Documents/A.txt",
            "Users/Mira/Documents/a.txt",
            "Users/Mira/Publicity/a.txt",
            "Users/Mira/Documents/steamapps-notes.txt",
        ]
        es = [entry(p) for p in paths]
        es[0]["attributes"] = 0x00000001 | 0x00080000  # read-only and pinned
        es[1]["attributes"] = 0x00000200  # sparse
        p = planned(es)
        self.assertEqual(p["not_copied_items"], [])
        self.assertEqual(sorted(x["source"] for x in p["copy"]), sorted(paths))
        clouds = {x["source"] for x in p["copy"] if x["category"] == "Cloud"}
        self.assertEqual(clouds, set())
        self.assertEqual(p["status"], "ready")

    def test_order_does_not_change_plan(self) -> None:
        es = [entry(f"Users/Mira/Documents/{i}.txt", i) for i in range(5)]
        self.assertEqual(planned(es), planned(list(reversed(es))))

    def test_space_boundary_and_reserve(self) -> None:
        es = [entry("Users/Mira/Documents/a.txt", 4097), entry("Users/Mira/Documents/empty", 0)]
        p = planned(es, free_bytes=8192)
        self.assertTrue(p["space"]["fits"])
        self.assertEqual(p["space"]["remaining_bytes"], 0)
        p = planned(es, free_bytes=8191)
        self.assertFalse(p["space"]["fits"])
        self.assertEqual(p["space"]["shortfall_bytes"], 1)
        self.assertEqual(p["status"], "not_enough_space")
        p = planned(es, free_bytes=8192, reserve_bytes=100)
        self.assertEqual(p["space"]["shortfall_bytes"], 100)

    def test_incomplete_and_truncated(self) -> None:
        d = inventory([entry("Users/Mira/Documents/a.txt")])
        d["walk"]["complete"] = False
        d["walk"]["stopped_by"] = ["time"]
        p = cp.build_plan(d, BIG)
        self.assertFalse(p["complete"])
        self.assertIn("incomplete", p["warnings"])
        d = inventory([entry("Users/Mira/Documents/a.txt"), entry("Users/Mira/Documents/b.txt")])
        d["details"]["entries"].pop()
        with self.assertRaises(cp.PlanError):
            cp.build_plan(d, BIG)
        d["details"]["truncated"] = True
        p = cp.build_plan(d, BIG)
        self.assertEqual(p["status"], "check")
        self.assertIn("details_truncated", p["warnings"])

    def test_unknown_attributes_are_reported(self) -> None:
        p = planned([entry("Users/Mira/Documents/a.txt", attrs=None)])
        self.assertIn("attributes_unknown", p["warnings"])

    def test_root_unreadable(self) -> None:
        p = planned([entry("", kind="unreadable")])
        self.assertEqual(p["not_copied_items"][0]["reason"], "unreadable")


class Summary(unittest.TestCase):
    def test_estimate_by_file_type(self) -> None:
        d = summary(
            {
                "documents": (2, 100),
                "images": (1, 200),
                "music": (1, 300),
                "video": (1, 400),
                "archives": (1, 500),
                "programs": (3, 9000),
                "other": (1, 600),
            }
        )
        p = cp.build_plan(d, BIG)
        self.assertEqual(p["mode"], "estimate")
        self.assertEqual(p["status"], "check")
        self.assertIn("estimate", p["warnings"])
        self.assertEqual(p["space"]["content_bytes"], 2100)
        self.assertEqual(p["space"]["estimated_disk_bytes"], 2100 + 7 * 4095)
        self.assertEqual(
            {c["category"] for c in p["categories"]},
            {"Documents", "Pictures", "Music", "Videos", "Archives", "Other"},
        )
        programs = [r for r in p["not_copied"] if r["reason"] == "programs"][0]
        self.assertEqual((programs["count"], programs["known_bytes"]), (3, 9000))
        self.assertEqual(p["copy"], [])

    def test_overlapping_counts_are_not_added(self) -> None:
        d = summary({"documents": (4, 1000)})
        d["cloud_only"].update(
            certain_files=1,
            certain_bytes=100,
            heuristic_files=1,
            heuristic_bytes=50,
            unreadable_cloud_folders=1,
        )
        d["browsers"]["firefox"] = {"present": True, "files": 1, "bytes": 200}
        d["steam"] = {"present": True, "libraries": 1, "files": 1, "bytes": 300}
        d["walk"].update(
            links_not_followed=3, unreadable=2, special_files=1, other_devices_skipped=1
        )
        p = cp.build_plan(d, BIG)
        r = {x["reason"]: x for x in p["not_copied"]}
        self.assertEqual(p["space"]["content_bytes"], 1000)
        self.assertEqual(p["space"]["minimum_content_bytes"], 350)
        self.assertTrue(r["cloud_only"]["overlaps_other_counts"])
        self.assertEqual(r["link"]["count"], 2)
        self.assertEqual(r["cloud_folder"]["count"], 1)
        self.assertEqual(r["unreadable"]["unknown_size"], 2)

    def test_warnings(self) -> None:
        d = summary({}, cloud=False, profiles=("Mira", "Oleh"))
        d["hibernation"] = {"hiberfil_present": True, "warning": "hibernated"}
        p = cp.build_plan(d, 0)
        for w in ("cloud_not_checked", "hibernation", "multiple_profiles", "estimate"):
            self.assertIn(w, p["warnings"])
        self.assertEqual(p["status"], "check")
        with self.assertRaises(cp.PlanError):
            cp.build_plan(d, 0, profile="user1")

    def test_bitlocker(self) -> None:
        d = inventory([entry("Users/Mira/Documents/a.txt", 50)])
        for flag, change in ((True, False), (False, True)):
            x = copy.deepcopy(d)
            if change:
                x["bitlocker"] = wdi.bitlocker_state("BitLocker", "")
            p = cp.build_plan(x, BIG, bitlocker_locked=flag)
            self.assertEqual(p["status"], "blocked")
            self.assertEqual(p["copy"], [])
            self.assertEqual(p["not_copied"][0]["reason"], "bitlocker")
        p = cp.build_plan(None, BIG, bitlocker_locked=True)
        self.assertEqual(p["status"], "blocked")
        with self.assertRaises(cp.PlanError):
            cp.build_plan(None, BIG)

    def test_saved_windisk_report(self) -> None:
        report = windisk.Report(
            folder=Path("/invented/Mira/OneDrive"), cloud_only=2, local=3
        ).as_dict()
        notes = windisk.Notes(
            moved=["OneDrive/Documents"], google_links=1, google_drive=True
        ).as_dict()
        d = inventory([entry("Users/Mira/Documents/a.txt")])
        p = cp.build_plan(d, BIG, windisk_report=[report, notes])
        self.assertEqual(p["windisk"]["cloud_only"], 2)
        self.assertIn("windisk", p["warnings"])
        self.assertIn("moved", p["warnings"])
        self.assertEqual(len(p["copy"]), 1)
        self.assertNotIn("/invented/", json.dumps(p))
        with self.assertRaises(cp.PlanError):
            cp.build_plan(d, BIG, windisk_report=[{"folder": "x"}])

    def test_input_is_not_modified(self) -> None:
        d = inventory([entry("Users/Mira/Documents/a.txt")])
        before = copy.deepcopy(d)
        cp.build_plan(d, BIG)
        self.assertEqual(d, before)


class CommandLine(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)
        self.file = self.tmp / "inventory.json"
        self.save(inventory([entry("Users/Mira/Documents/a.txt", 20)]))

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def save(self, data) -> None:
        self.file.write_text(json.dumps(data), encoding="utf-8")

    def run_cli(self, *args: str, flag: str | None = "1") -> tuple[int, str, str]:
        out, err = io.StringIO(), io.StringIO()
        env = {} if flag is None else {cp.ENABLE_ENV: flag}
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = cp.main(list(args), env=env)
        return code, out.getvalue(), err.getvalue()

    def plan(self, *args: str) -> tuple[int, str, str]:
        return self.run_cli(str(self.file), "--free-bytes", "1MiB", *args)

    def test_disabled_by_default(self) -> None:
        code, out, err = self.run_cli(str(self.file), "--free-bytes", "1", flag=None)
        self.assertEqual(code, 2)
        self.assertEqual(out, "")
        self.assertIn("switched off", err)
        self.assertEqual(self.run_cli(str(self.file), "--free-bytes", "9999", flag="0")[0], 2)
        self.assertEqual(
            self.run_cli(str(self.file), "--free-bytes", "9999", "--enable", flag=None)[0], 0
        )
        self.assertEqual(self.run_cli("--help", flag=None)[0], 0)

    def test_exit_codes_and_formats(self) -> None:
        code, out, _ = self.plan("--format", "json")
        self.assertEqual(code, 0)
        self.assertEqual(json.loads(out)["status"], "ready")
        code, out, _ = self.plan("--format", "both", "--lang", "uk")
        self.assertEqual(code, 0)
        self.assertIn("План копіювання", out)
        code, out, _ = self.run_cli(str(self.file), "--free-bytes", "0", "--lang", "es")
        self.assertEqual(code, 1)
        self.assertIn("No hay espacio suficiente", out)
        code, out, _ = self.run_cli("--bitlocker-locked", "--free-bytes", "1", "--format", "json")
        self.assertEqual(code, 1)
        self.assertEqual(json.loads(out)["status"], "blocked")

    def test_usage_errors(self) -> None:
        for args in (
            (),
            (str(self.file),),
            ("--free-bytes", "1"),
            (str(self.file), "--free-bytes", "-1"),
            (str(self.file), "--free-bytes", "1.5"),
            (str(self.file), "--free-bytes", "nan"),
            (str(self.file), "--free-bytes", "9X"),
            (str(self.file), "--free-bytes", str(2**63)),
            (str(self.file), "--free-bytes", "1", "--lang", "de"),
            (str(self.file), "--free", "1"),
            (str(self.file), "--free-bytes", "1", "--copy"),
        ):
            with self.subTest(args=args):
                self.assertEqual(self.run_cli(*args)[0], 2)

    def test_bad_target_home(self) -> None:
        for home in ("relative", "/home/../etc", "/home//x", "//server", "/home/a\nb", ""):
            with self.subTest(home=home):
                self.assertEqual(self.plan("--target-home", home)[0], 2)
        self.assertEqual(self.plan("--target-home", "/")[0], 0)

    def test_invalid_json(self) -> None:
        for raw in (
            b"{",
            b"\xff",
            b"[]",
            b"null",
            b'{"a": 1, "a": 2}',
            b'{"a": NaN}',
            b"[" * 100 + b"]" * 100,
            b"[" * 100000,
            json.dumps({"unexpected": True}).encode(),
        ):
            with self.subTest(raw=raw[:20]):
                self.file.write_bytes(raw)
                self.assertEqual(self.plan()[0], 2)

    def test_invalid_schema(self) -> None:
        good = inventory([entry("Users/Mira/Documents/a.txt")])
        changes = [
            lambda d: d.pop("walk"),
            lambda d: d.update(extra=1),
            lambda d: d["categories"]["documents"].update(bytes=True),
            lambda d: d["categories"]["documents"].update(files=-1),
            lambda d: d["categories"]["documents"].update(files=0, bytes=5),
            lambda d: d["user_profiles"].update(count=2),
            lambda d: d["walk"].update(complete=False),
            lambda d: d["walk"].update(stopped_by=[{}]),
            lambda d: d.update(bitlocker="maybe"),
            lambda d: d["cloud_only"].update(certain_files=99),
            lambda d: d["details"].update(version=2),
            lambda d: d["details"]["entries"][0].update(type=[]),
            lambda d: d["details"]["entries"][0].update(bytes=None),
            lambda d: d["details"]["entries"][0].update(cloud=[]),
            lambda d: d["details"]["entries"][0].update(path="Users/Other/Documents/a.txt"),
        ]
        for i, change in enumerate(changes):
            with self.subTest(i=i):
                d = copy.deepcopy(good)
                change(d)
                self.save(d)
                code, out, err = self.plan()
                self.assertEqual(code, 2, err)
                self.assertEqual(out, "")
                self.assertNotIn("Traceback", err)

    def test_input_size_and_file_types(self) -> None:
        with mock.patch.object(cp, "MAX_INPUT_BYTES", 10):
            self.assertEqual(self.plan()[0], 2)
        link = self.tmp / "link.json"
        link.symlink_to(self.file)
        fifo = self.tmp / "fifo"
        os.mkfifo(fifo)
        for p in (link, fifo, self.tmp, self.tmp / "missing", Path("/dev/null")):
            with self.subTest(path=str(p)):
                self.assertEqual(self.run_cli(str(p), "--free-bytes", "1")[0], 2)

    def test_text_escapes_control_characters(self) -> None:
        self.save(inventory([entry("Users/Mira/Documents/a\x1b[31m\u202e.txt")]))
        code, out, _ = self.plan()
        self.assertEqual(code, 1)
        self.assertNotIn("\x1b", out)
        self.assertNotIn("\u202e", out)
        self.assertIn("\\u{001b}", out)

    def test_translations(self) -> None:
        import string

        for key, values in cp.TEXTS.items():
            with self.subTest(key=key):
                self.assertEqual(len(values), 3)
                fields = []
                for v in values:
                    self.assertTrue(v.strip())
                    fields.append({f for _, f, _, _ in string.Formatter().parse(v) if f})
                self.assertEqual(fields[0], fields[1])
                self.assertEqual(fields[0], fields[2])
        for r in cp.ATTENTION | cp.GROUP_REASONS:
            self.assertIn("r." + r, cp.TEXTS)

    def test_read_only_process(self) -> None:
        target = self.tmp / "target-home"

        def snapshot() -> dict:
            return {
                str(p.relative_to(self.tmp)): (p.read_bytes() if p.is_file() else None)
                for p in self.tmp.rglob("*")
            }

        before = snapshot()
        env = dict(os.environ)
        env[cp.ENABLE_ENV] = "1"
        r = subprocess.run(
            [
                sys.executable,
                str(TOOL),
                str(self.file),
                "--free-bytes",
                "1MiB",
                "--target-home",
                str(target),
                "--format",
                "json",
            ],
            capture_output=True,
            text=True,
            env=env,
            cwd=self.tmp,
            timeout=60,
        )
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(snapshot(), before)
        self.assertFalse(target.exists())

    def test_static_read_only(self) -> None:
        tree = ast.parse(TOOL.read_text(encoding="utf-8"))
        forbidden = {"subprocess", "socket", "urllib", "http", "shutil", "ctypes"}
        for n in ast.walk(tree):
            if isinstance(n, ast.Import):
                self.assertFalse({a.name.split(".")[0] for a in n.names} & forbidden)
            elif isinstance(n, ast.ImportFrom) and n.module:
                self.assertNotIn(n.module.split(".")[0], forbidden)
            elif isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute):
                self.assertNotIn(
                    n.func.attr,
                    {
                        "write_bytes",
                        "write_text",
                        "mkdir",
                        "unlink",
                        "rename",
                        "rmdir",
                        "copyfile",
                        "copytree",
                        "system",
                        "scandir",
                        "listdir",
                        "walk",
                    },
                )
            elif isinstance(n, ast.Call) and isinstance(n.func, ast.Name):
                self.assertNotEqual(n.func.id, "open")


class InventoryIntegration(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)
        self.root = self.tmp / "disk"
        for rel, size in (
            ("Users/MiraInvented/Documents/a.txt", 11),
            ("Users/MiraInvented/Pictures/b.jpg", 22),
            ("Users/MiraInvented/OneDrive/cloud.txt", 33),
            ("Windows/system.dll", 44),
            ("Program Files/App/app.exe", 55),
        ):
            p = self.root / rel
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_bytes(b"x" * size)
        (self.root / "Users/MiraInvented/Documents/link").symlink_to(self.root / "Windows")

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def cli(self, *args: str, plan_flag: bool = True) -> tuple[int, str, str]:
        env = {wdi.ENV_FLAG: "1"}
        if plan_flag:
            env[cp.ENABLE_ENV] = "1"
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            try:
                code = wdi.main(["scan", str(self.root), *args], env=env)
            except SystemExit as e:
                code = int(e.code or 0)
        return code, out.getvalue(), err.getvalue()

    def test_default_inventory_remains_anonymous(self) -> None:
        code, out, _ = self.cli("--json", "--cloud-only")
        self.assertEqual(code, 0)
        self.assertNotIn("details", json.loads(out))
        self.assertNotIn("MiraInvented", out)
        self.assertEqual(cp.build_plan(json.loads(out), BIG)["mode"], "estimate")

    def test_detailed_inventory_to_plan(self) -> None:
        def attrs(path: str):
            if path.endswith("cloud.txt"):
                return wdi.FILE_ATTRIBUTE_OFFLINE
            return 0x20

        with mock.patch.object(wdi, "ntfs_attributes", side_effect=attrs):
            code, out, err = self.cli("--json", "--details")
        self.assertEqual(code, 1)  # the inventory warns about the cloud-only file
        self.assertIn("private", err)
        d = json.loads(out)
        self.assertEqual(d["details"]["profiles"], ["MiraInvented"])
        self.assertEqual(self.cli("--json", "--details", plan_flag=False)[0], 2)
        self.assertEqual(self.cli("--details")[0], 2)
        p = cp.build_plan(d, BIG)
        self.assertEqual(
            sorted(x["target"] for x in p["copy"]),
            ["~/From Windows/Documents/a.txt", "~/From Windows/Pictures/b.jpg"],
        )
        reasons = {r["reason"]: r["count"] for r in p["not_copied"]}
        self.assertEqual(
            reasons,
            {
                "cloud_only": 1,
                "link": 1,
                "programs": 1,
                "system": 1,
            },
        )

    def test_details_limit_marks_truncation(self) -> None:
        with mock.patch.object(cp, "MAX_DETAIL_ENTRIES", 1):
            code, out, _ = self.cli("--json", "--details")
        self.assertEqual(code, 0)
        d = json.loads(out)
        self.assertTrue(d["details"]["truncated"])
        self.assertEqual(len(d["details"]["entries"]), 1)
        self.assertIn("details_truncated", cp.build_plan(d, BIG)["warnings"])

    def test_details_depth_limit(self) -> None:
        _, out, _ = self.cli("--json", "--details", "--max-depth", "2")
        p = cp.build_plan(json.loads(out), BIG)
        self.assertFalse(p["complete"])
        self.assertIn("too_deep", {r["reason"] for r in p["not_copied"]})


if __name__ == "__main__":
    unittest.main()
