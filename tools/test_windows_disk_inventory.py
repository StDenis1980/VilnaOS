#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Tests for tools/windows_disk_inventory.py (D192). Fake trees in temporary folders only."""

from __future__ import annotations

import ast
import contextlib
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.dont_write_bytecode = True

import windows_disk_inventory as wdi  # noqa: E402

TOOL = HERE / "windows_disk_inventory.py"

# Invented names that must never show up in the output.
HOSTILE_NAMES = [
    "ZqxvSecretReport.docx",
    "MeetingWithBob.PDF",
    "\u202egnp.exe",  # bidi override
    "photo\u200bhidden.jpg",
    "back\\slash.txt",
    "new\nline.txt",
    "tab\there.mp3",
    "\u0410lice-diary.txt",
    "x" * 200 + ".zip",
]
USER_NAMES = ["alice-invented", "BobInvented", "\u202eeviluser"]


def put(path: Path, size: int = 10) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"a" * size)


class Base(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)
        self.root = self.tmp / "disk"
        self.root.mkdir()

    def tearDown(self) -> None:
        # restore permissions so cleanup works
        for d, _dirs, _files in os.walk(self.tmp):
            with contextlib.suppress(OSError):
                os.chmod(d, 0o700)
        self._tmp.cleanup()

    def run_tool(self, *args: str, flag: str | None = "1") -> subprocess.CompletedProcess:
        env = dict(os.environ)
        env.pop("VILNA_WINDOWS_DISK_INVENTORY", None)
        if flag is not None:
            env["VILNA_WINDOWS_DISK_INVENTORY"] = flag
        return subprocess.run(
            [sys.executable, str(TOOL), *args],
            capture_output=True,
            text=True,
            env=env,
            timeout=120,
            cwd=self.tmp,
        )

    def scan(self, *extra: str, path: Path | None = None) -> tuple[int, dict, str]:
        r = self.run_tool("scan", str(path or self.root), "--json", *extra)
        data = json.loads(r.stdout) if r.stdout.strip() else {}
        return r.returncode, data, r.stdout + r.stderr

    def fake_windows(self) -> None:
        for u in USER_NAMES:
            put(self.root / "Users" / u / "Documents" / "a.docx", 100)
        for n in ("Public", "Default", "All Users"):
            (self.root / "Users" / n).mkdir(parents=True)
        (self.root / "Windows" / "System32").mkdir(parents=True)


class Inventory(Base):
    def test_profiles_counted_not_named(self) -> None:
        self.fake_windows()
        code, d, out = self.scan()
        self.assertEqual(code, 0, out)
        self.assertEqual(d["user_profiles"]["count"], 3)
        self.assertEqual(d["user_profiles"]["labels"], ["user1", "user2", "user3"])
        for u in USER_NAMES:
            self.assertNotIn(u, out)

    def test_users_file_not_profile(self) -> None:
        (self.root / "Users").mkdir()
        put(self.root / "Users" / "desktop.ini")
        (self.root / "Users" / "someone").mkdir()
        _, d, _ = self.scan()
        self.assertEqual(d["user_profiles"]["count"], 1)

    def test_categories(self) -> None:
        files = {
            "a.pdf": "documents",
            "b.DOCX": "documents",
            "c.jpg": "images",
            "d.mkv": "video",
            "e.mp3": "music",
            "f.zip": "archives",
            "g.exe": "programs",
            "h.dll": "programs",
            "i.unknownext": "other",
            "noext": "other",
            ".hidden": "other",
        }
        for name in files:
            put(self.root / "data" / name, 7)
        _, d, _ = self.scan()
        for name, cat in files.items():
            with self.subTest(name=name):
                self.assertGreaterEqual(d["categories"][cat]["files"], 1)
        total = sum(v["files"] for v in d["categories"].values())
        self.assertEqual(total, len(files))
        self.assertEqual(sum(v["bytes"] for v in d["categories"].values()), 7 * len(files))

    def test_category_function(self) -> None:
        self.assertEqual(wdi.category_of("x.tar.gz"), "archives")
        self.assertEqual(wdi.category_of("archive."), "other")
        self.assertEqual(wdi.category_of("..."), "other")

    def test_browsers(self) -> None:
        put(
            self.root
            / "Users/u1/AppData/Roaming/Mozilla/Firefox/Profiles/abc.default/places.sqlite",
            50,
        )
        put(self.root / "Users/u1/AppData/Local/Google/Chrome/User Data/Default/History", 30)
        put(self.root / "Users/u2/AppData/Local/Microsoft/Edge/User Data/Default/History", 20)
        _, d, _ = self.scan()
        self.assertEqual(d["browsers"]["firefox"], {"present": True, "files": 1, "bytes": 50})
        self.assertEqual(d["browsers"]["chrome"], {"present": True, "files": 1, "bytes": 30})
        self.assertEqual(d["browsers"]["edge"], {"present": True, "files": 1, "bytes": 20})

    def test_browser_path_outside_users_not_counted(self) -> None:
        put(self.root / "Backup/u1/AppData/Roaming/Mozilla/Firefox/Profiles/x/places.sqlite", 50)
        _, d, _ = self.scan()
        self.assertFalse(d["browsers"]["firefox"]["present"])

    def test_dotfile_extension(self) -> None:
        put(self.root / ".pdf", 5)
        _, d, _ = self.scan()
        self.assertEqual(d["categories"]["other"]["files"], 1)
        self.assertEqual(d["categories"]["documents"]["files"], 0)

    def test_mountinfo_longest_match_wins(self) -> None:
        mi = self.tmp / "mountinfo"
        bit = self.tmp / "bit"
        bit.mkdir()
        mi.write_text(
            "2 1 0:2 / " + os.path.realpath(bit) + " rw - fuse.bitlk /dev/z ro\n"
            "1 0 0:1 / / rw - ext4 /dev/x rw\n"
        )
        self.assertEqual(wdi.mount_info(bit, str(mi))[0], "fuse.bitlk")

    def test_time_limit_inside_big_folder(self) -> None:
        for i in range(2500):
            (self.root / f"f{i}.txt").write_bytes(b"x")
        calls = {"n": 0}

        def clock() -> float:
            calls["n"] += 1
            return 0.0 if calls["n"] < 3 else 100.0

        inv = wdi.walk(self.root, max_seconds=3, clock=clock)
        self.assertIn("time", inv.stopped)
        self.assertLess(inv.entries, 2500)

    def test_browser_folder_names_elsewhere_not_counted(self) -> None:
        put(self.root / "Backup/Mozilla/Firefox/Profiles/x/places.sqlite", 50)
        _, d, _ = self.scan()
        self.assertFalse(d["browsers"]["firefox"]["present"])

    def test_case_insensitive_windows_names(self) -> None:
        put(self.root / "users/u1/appdata/roaming/mozilla/firefox/profiles/p/cookies.sqlite", 5)
        _, d, _ = self.scan()
        self.assertTrue(d["browsers"]["firefox"]["present"])
        self.assertEqual(d["user_profiles"]["count"], 1)

    def test_outlook(self) -> None:
        put(self.root / "Users/u1/Documents/Outlook Files/mail.pst", 1000)
        put(self.root / "Users/u1/AppData/Local/Microsoft/Outlook/cache.OST", 500)
        _, d, out = self.scan()
        self.assertEqual(d["outlook_mail"], {"present": True, "files": 2, "bytes": 1500})
        self.assertNotIn("mail.pst", out)

    def test_steam(self) -> None:
        put(self.root / "Program Files (x86)/Steam/steamapps/common/game/data.bin", 400)
        put(self.root / "SteamLibrary/steamapps/appmanifest_1.acf", 100)
        _, d, out = self.scan()
        self.assertTrue(d["steam"]["present"])
        self.assertEqual(d["steam"]["libraries"], 2)
        self.assertEqual(d["steam"]["files"], 2)
        self.assertEqual(d["steam"]["bytes"], 500)
        self.assertNotIn("SteamLibrary", out)

    def test_hiberfil_warning(self) -> None:
        put(self.root / "hiberfil.sys", 10)
        code, d, _ = self.scan()
        self.assertEqual(code, 1)
        self.assertTrue(d["hibernation"]["hiberfil_present"])
        self.assertIn("not safe", d["hibernation"]["warning"])
        r = self.run_tool("scan", str(self.root))
        self.assertIn("Warning:", r.stdout)

    def test_hiberfil_case_and_location(self) -> None:
        put(self.root / "Hiberfil.SYS", 10)
        _, d, _ = self.scan()
        self.assertTrue(d["hibernation"]["hiberfil_present"])
        (self.root / "Hiberfil.SYS").unlink()
        put(self.root / "sub/hiberfil.sys", 10)
        code, d, _ = self.scan()
        self.assertFalse(d["hibernation"]["hiberfil_present"])
        self.assertEqual(code, 0)

    def test_filesystem_info(self) -> None:
        _, d, _ = self.scan()
        self.assertIsInstance(d["filesystem"]["total_bytes"], int)
        self.assertGreater(d["filesystem"]["total_bytes"], 0)
        self.assertIn("not visible", d["bitlocker"])

    def test_mountinfo_parsing(self) -> None:
        mi = self.tmp / "mountinfo"
        mi.write_text(
            "1 0 0:1 / / rw - ext4 /dev/x rw\n"
            "2 1 0:2 / /mnt/win\\040disk rw - ntfs3 /dev/y ro\\n"
            "3 1 0:3 / /mnt/bit rw - fuse.bitlk /dev/z ro\n"
        )
        disk = self.tmp / "win disk"
        disk.mkdir()
        real = os.path.realpath(disk).replace(" ", chr(92) + "040")
        s = mi.read_text().replace("/mnt/win" + chr(92) + "040disk", real)
        s = s.replace("/mnt/bit", os.path.realpath(self.tmp / "bit"))
        mi.write_text(s)
        self.assertEqual(wdi.mount_info(disk, str(mi)), ("ntfs3", "/dev/y"))
        self.assertEqual(wdi.mount_info(self.tmp / "other", str(mi))[0], "ext4")
        self.assertEqual(wdi.mount_info(disk, str(self.tmp / "missing")), ("unknown", ""))
        self.assertIn("encrypted", wdi.bitlocker_state("fuse.bitlk", "/dev/z"))

    def test_text_output(self) -> None:
        self.fake_windows()
        r = self.run_tool("scan", str(self.root))
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("User profiles: 3 (user1, user2, user3)", r.stdout)
        self.assertIn("Files by category:", r.stdout)


class NoLeaks(Base):
    def build_hostile(self) -> None:
        for u in USER_NAMES:
            for n in HOSTILE_NAMES:
                put(self.root / "Users" / u / n, 3)
            put(self.root / "Users" / u / "AppData/Roaming/Mozilla/Firefox/Profiles/p.x" / n, 3)
        (self.root / "Users" / "linkdir").symlink_to(self.tmp)

    def assert_clean(self, out: str) -> None:
        for n in HOSTILE_NAMES + USER_NAMES:
            self.assertNotIn(n, out, ascii(n))
        for piece in ("Zqxv", "BobInvented", "alice-invented", "eviluser", "SecretReport", "p.x"):
            self.assertNotIn(piece, out)
        self.assertNotIn("\u202e", out)
        self.assertNotIn("\u200b", out)

    def test_json_output_has_no_names(self) -> None:
        self.build_hostile()
        _, _, out = self.scan()
        self.assert_clean(out)

    def test_text_output_has_no_names(self) -> None:
        self.build_hostile()
        r = self.run_tool("scan", str(self.root))
        self.assert_clean(r.stdout + r.stderr)

    def test_errors_have_no_names(self) -> None:
        bad = self.tmp / HOSTILE_NAMES[0]
        bad.write_text("x")
        r = self.run_tool("scan", str(bad))
        self.assertEqual(r.returncode, 2)
        self.assertNotIn("Zqxv", r.stderr)

    def test_unreadable_folder_no_names(self) -> None:
        if os.geteuid() == 0:
            self.skipTest("permissions do not apply to root")
        locked = self.root / "Users" / "LockedUserName"
        put(locked / "file.txt")
        os.chmod(locked, 0)
        _, d, out = self.scan()
        self.assertEqual(d["walk"]["unreadable"], 1)
        self.assertNotIn("LockedUserName", out)


class LinksAndLimits(Base):
    def test_symlinks_not_followed(self) -> None:
        outside = self.tmp / "outside"
        put(outside / "big.pdf", 5000)
        (self.root / "link").symlink_to(outside)
        (self.root / "filelink").symlink_to(outside / "big.pdf")
        _, d, _ = self.scan()
        self.assertEqual(d["categories"]["documents"]["files"], 0)
        self.assertEqual(d["walk"]["links_not_followed"], 2)

    def test_broken_links(self) -> None:
        (self.root / "broken").symlink_to(self.root / "nowhere")
        (self.root / "loop").symlink_to(self.root / "loop")
        code, d, _ = self.scan()
        self.assertEqual(code, 0)
        self.assertEqual(d["walk"]["links_not_followed"], 2)

    def test_symlink_loop_inside(self) -> None:
        (self.root / "a").mkdir()
        (self.root / "a" / "up").symlink_to(self.root)
        code, d, _ = self.scan()
        self.assertEqual(code, 0)
        self.assertEqual(d["walk"]["folders"], 1)

    def test_root_is_symlink_refused(self) -> None:
        link = self.tmp / "rootlink"
        link.symlink_to(self.root)
        r = self.run_tool("scan", str(link))
        self.assertEqual(r.returncode, 2)
        self.assertIn("symbolic link", r.stderr)

    def test_deep_nesting(self) -> None:
        p = self.root
        for i in range(120):
            p = p / f"d{i}"
        put(p / "deep.txt")
        code, d, _ = self.scan()
        self.assertEqual(code, 1)
        self.assertIn("depth", d["walk"]["stopped_by"])
        code, d, _ = self.scan("--max-depth", "200")
        self.assertEqual(code, 0)
        self.assertEqual(d["categories"]["documents"]["files"], 1)

    def test_many_small_files_and_entry_limit(self) -> None:
        d = self.root / "many"
        d.mkdir()
        for i in range(3000):
            (d / f"f{i}.txt").write_bytes(b"x")
        code, data, _ = self.scan()
        self.assertEqual(code, 0)
        self.assertEqual(data["categories"]["documents"]["files"], 3000)
        code, data, _ = self.scan("--max-entries", "100")
        self.assertEqual(code, 1)
        self.assertIn("entries", data["walk"]["stopped_by"])
        self.assertFalse(data["walk"]["complete"])
        r = self.run_tool("scan", str(self.root), "--max-entries", "100")
        self.assertIn("at least", r.stdout)

    def test_time_limit(self) -> None:
        for i in range(10):
            put(self.root / f"d{i}" / "f.txt")
        ticks = iter(range(0, 10000))
        inv = wdi.walk(self.root, max_seconds=3, clock=lambda: next(ticks))
        self.assertIn("time", inv.stopped)

    def test_fifo_not_opened(self) -> None:
        os.mkfifo(self.root / "pipe")
        code, d, _ = self.scan()
        self.assertEqual(code, 0)
        self.assertEqual(d["walk"]["special_files"], 1)

    def test_limit_arguments(self) -> None:
        for args in (
            ("--max-entries", "0"),
            ("--max-depth", "-1"),
            ("--max-seconds", "abc"),
            ("--max-depth", "1000"),
        ):
            with self.subTest(args=args):
                self.assertEqual(self.run_tool("scan", str(self.root), *args).returncode, 2)

    def test_never_writes(self) -> None:
        self.fake_windows()
        put(self.root / "hiberfil.sys")
        before = {}
        for d, dirs, files in os.walk(self.root):
            for n in dirs + files:
                p = Path(d) / n
                st = p.lstat()
                before[str(p)] = (st.st_mtime_ns, st.st_size, st.st_mode)
        self.scan()
        self.run_tool("scan", str(self.root))
        after = {}
        for d, dirs, files in os.walk(self.root):
            for n in dirs + files:
                p = Path(d) / n
                st = p.lstat()
                after[str(p)] = (st.st_mtime_ns, st.st_size, st.st_mode)
        self.assertEqual(before, after)
        self.assertEqual(sorted(x.name for x in self.tmp.iterdir()), ["disk"])

    def test_no_file_content_opened(self) -> None:
        tree = ast.parse(TOOL.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute):
                self.assertNotIn(
                    node.func.attr,
                    {
                        "write_text",
                        "write_bytes",
                        "mkdir",
                        "unlink",
                        "rename",
                        "remove",
                        "chmod",
                        "utime",
                    },
                )
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Name):
                self.assertNotEqual(node.func.id, "open" if False else "nope")
        opens = [
            n
            for n in ast.walk(tree)
            if isinstance(n, ast.Call) and isinstance(n.func, ast.Name) and n.func.id == "open"
        ]
        self.assertEqual(len(opens), 1)  # only /proc/self/mountinfo


class CommandLine(Base):
    def test_switched_off(self) -> None:
        r = self.run_tool("scan", str(self.root), flag=None)
        self.assertEqual(r.returncode, 2)
        self.assertIn("switched off", r.stderr)

    def test_help_without_flag(self) -> None:
        self.assertEqual(self.run_tool("--help", flag=None).returncode, 0)

    def test_usage(self) -> None:
        for args in ((), ("scan",), ("walk", str(self.root)), ("scan", str(self.root), "x")):
            with self.subTest(args=args):
                self.assertEqual(self.run_tool(*args).returncode, 2)

    def test_bad_paths(self) -> None:
        f = self.tmp / "file"
        f.write_text("x")
        for p in (f, self.tmp / "missing"):
            with self.subTest(p=p.name):
                r = self.run_tool("scan", str(p))
                self.assertEqual(r.returncode, 2)
                if p.name == "file":
                    self.assertIn("not a folder", r.stderr)
                else:
                    self.assertIn("cannot read PATH", r.stderr)

    def test_entry_limit_stops_between_folders(self) -> None:
        # The root holds exactly two folders, each with a file inside. With
        # --max-entries 2 the walk must stop before opening either folder.
        root = self.tmp / "between"
        for name in ("a", "b"):
            (root / name).mkdir(parents=True)
            (root / name / "f.txt").write_text("x")
        code, data, _ = self.scan("--max-entries", "2", path=root)
        self.assertEqual(data["walk"]["entries"], 2)
        self.assertEqual(data["walk"]["stopped_by"], ["entries"])
        self.assertEqual(code, 1)

    def test_stdlib_no_network(self) -> None:
        tree = ast.parse(TOOL.read_text(encoding="utf-8"))
        mods = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                mods |= {a.name.split(".")[0] for a in node.names}
            elif isinstance(node, ast.ImportFrom) and node.module:
                mods.add(node.module.split(".")[0])
        # Only the optional --details mode uses the local copy planner, itself stdlib only.
        if "windows_copy_plan" in mods:
            local = ast.parse((HERE / "windows_copy_plan.py").read_text(encoding="utf-8"))
            for sub in ast.walk(local):
                if isinstance(sub, ast.Import):
                    found = {a.name.split(".")[0] for a in sub.names}
                elif isinstance(sub, ast.ImportFrom) and sub.module:
                    found = {sub.module.split(".")[0]}
                else:
                    continue
                self.assertLessEqual(
                    found,
                    set(sys.stdlib_module_names)
                    | {"drive_report", "windows_disk_inventory", "vilna_windisk"},
                )
                self.assertFalse(found & {"subprocess", "socket", "urllib", "http"})
            mods.discard("windows_copy_plan")
        self.assertLessEqual(mods, set(sys.stdlib_module_names))
        self.assertFalse(mods & {"subprocess", "socket", "urllib", "http"})


if __name__ == "__main__":
    unittest.main()
