#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Tests for OneDrive "cloud-only" detection in tools/windows_disk_inventory.py (D284).

A real NTFS disk with OneDrive placeholders cannot be made without root, so the
fixtures are ordinary files in temporary folders. The NTFS extended attributes
(system.ntfs_attrib_be, system.ntfs_reparse_data) are supplied by a fake
os.getxattr, either in this process or, for command-line runs, through a small
sitecustomize module that reads a JSON table named by D284_XATTR_TABLE.
ntfs-3g's unreadable cloud folders are symbolic links with its target text.
Sparse files are made with truncate. All names are invented.

The tests of the proposed change are marked as expected failures while the
module has no cloud-only support, so the file passes on unchanged main too.
"""

from __future__ import annotations

import ast
import contextlib
import errno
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
sys.dont_write_bytecode = True

import windows_disk_inventory as wdi  # noqa: E402

TOOL = HERE / "windows_disk_inventory.py"
PATCHED = hasattr(wdi, "classify_cloud_file")
needs_patch = (lambda f: f) if PATCHED else unittest.expectedFailure

FILE_ATTRIBUTE_DIRECTORY = 0x10
FILE_ATTRIBUTE_ARCHIVE = 0x20
REPARSE = 0x400
OFFLINE = 0x1000
PINNED = 0x80000
UNPINNED = 0x100000
RECALL_ON_OPEN = 0x40000
RECALL_ON_DATA_ACCESS = 0x400000

CLOUD_FILE = REPARSE | RECALL_ON_DATA_ACCESS | FILE_ATTRIBUTE_ARCHIVE
LOCAL_PLACEHOLDER = REPARSE | FILE_ATTRIBUTE_ARCHIVE  # hydrated OneDrive file
PLAIN_FILE = FILE_ATTRIBUTE_ARCHIVE

TAG_CLOUD = 0x9000001A
TAG_CLOUD_7 = 0x9000701A
TAG_CLOUD_F = 0x9000F01A
TAG_SYMLINK = 0xA000000C
TAG_MOUNT_POINT = 0xA0000003
TAG_WSL = 0x80000021

# Invented names that must never show up in the output.
SECRET_NAMES = ["ZqxvCloudPlan.docx", "QqlvPrivate", "OneDrive - ZqxvCorp"]

SITECUSTOMIZE = """
import atexit
import errno
import json
import os

_table_path = os.environ.get("D284_XATTR_TABLE")
if _table_path:
    with open(_table_path, encoding="utf-8") as _fh:
        _table = json.load(_fh)
    _real = os.getxattr
    _calls = os.environ.get("D284_XATTR_CALLS")
    _seen = []

    def _fake(path, name, *, follow_symlinks=True):
        key = os.fsdecode(path)
        if _calls:
            _seen.append(name if isinstance(name, str) else os.fsdecode(name))
        entry = _table.get(key)
        if entry is None:
            raise OSError(errno.ENODATA, "no data", key)
        value = entry.get(name if isinstance(name, str) else os.fsdecode(name))
        if value is None:
            raise OSError(errno.ENODATA, "no data", key)
        if value == "EOPNOTSUPP":
            raise OSError(errno.EOPNOTSUPP, "not supported", key)
        if value == "EACCES":
            raise OSError(errno.EACCES, "denied", key)
        return bytes.fromhex(value)

    os.getxattr = _fake

    def _dump():
        if _calls:
            with open(_calls, "w", encoding="utf-8") as fh:
                json.dump(_seen, fh)

    atexit.register(_dump)
"""


def attrib_hex(value: int) -> str:
    return value.to_bytes(4, "big").hex()


def reparse_hex(tag: int, data: bytes = b"") -> str:
    return (tag.to_bytes(4, "little") + len(data).to_bytes(2, "little") + b"\0\0" + data).hex()


def sparse(path: Path, size: int) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "wb") as fh:
        fh.truncate(size)


def put(path: Path, size: int = 10) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"a" * size)


class FakeXattrs:
    """Table for the fake os.getxattr used in this process."""

    def __init__(self) -> None:
        self.table: dict[str, dict[str, object]] = {}
        self.calls: list[tuple[str, str]] = []

    def set(self, path: Path, *, attrib: int | None = None, tag: int | None = None, **raw) -> None:
        entry = self.table.setdefault(str(path), {})
        if attrib is not None:
            entry["system.ntfs_attrib_be"] = attrib.to_bytes(4, "big")
        if tag is not None:
            entry["system.ntfs_reparse_data"] = bytes.fromhex(reparse_hex(tag))
        for name, value in raw.items():
            entry[name.replace("__", ".")] = value

    def __call__(self, path, name, *, follow_symlinks=True):
        key = os.fsdecode(path)
        self.calls.append((key, name))
        entry = self.table.get(key)
        if entry is None or name not in entry:
            raise OSError(errno.ENODATA, "no data", key)
        value = entry[name]
        if isinstance(value, OSError):
            raise value
        return value


class Base(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)
        self.root = self.tmp / "disk"
        self.root.mkdir()
        self.xattrs = FakeXattrs()

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def in_process(self, *args: str, cloud_env: str | None = None) -> tuple[int, str, str]:
        env = {"VILNA_WINDOWS_DISK_INVENTORY": "1"}
        if cloud_env is not None:
            env["VILNA_WINDOWS_DISK_CLOUD_ONLY"] = cloud_env
        out, err = io.StringIO(), io.StringIO()
        with (
            mock.patch.object(os, "getxattr", self.xattrs, create=True),
            contextlib.redirect_stdout(out),
            contextlib.redirect_stderr(err),
        ):
            code = wdi.main(["scan", str(self.root), *args], env=env)
        return code, out.getvalue(), err.getvalue()

    def scan(self, *args: str, cloud_env: str | None = "1") -> tuple[int, dict, str]:
        code, out, err = self.in_process("--json", *args, cloud_env=cloud_env)
        return code, json.loads(out) if out.strip() else {}, out + err

    def run_cli(
        self, *args: str, cloud_env: str | None = None, table: dict | None = None
    ) -> tuple[subprocess.CompletedProcess, list[str]]:
        """Runs the tool as a separate process, with a fake getxattr if table is given."""
        env = dict(os.environ)
        env.pop("VILNA_WINDOWS_DISK_INVENTORY", None)
        env.pop("VILNA_WINDOWS_DISK_CLOUD_ONLY", None)
        env["VILNA_WINDOWS_DISK_INVENTORY"] = "1"
        if cloud_env is not None:
            env["VILNA_WINDOWS_DISK_CLOUD_ONLY"] = cloud_env
        calls_file = self.tmp / "calls.json"
        if table is not None:
            site = self.tmp / "site"
            site.mkdir(exist_ok=True)
            (site / "sitecustomize.py").write_text(SITECUSTOMIZE, encoding="utf-8")
            table_file = self.tmp / "table.json"
            table_file.write_text(json.dumps(table), encoding="utf-8")
            env["PYTHONPATH"] = str(site)
            env["D284_XATTR_TABLE"] = str(table_file)
            env["D284_XATTR_CALLS"] = str(calls_file)
        r = subprocess.run(
            [sys.executable, str(TOOL), *args],
            capture_output=True,
            text=True,
            env=env,
            timeout=120,
            cwd=self.tmp,
        )
        calls = json.loads(calls_file.read_text()) if calls_file.exists() else []
        return r, calls

    def cli_table(self) -> dict:
        folder = self.root / "Users/QqlvPrivate/OneDrive - ZqxvCorp"
        f = folder / "ZqxvCloudPlan.docx"
        sparse(f, 5000)
        kept = folder / "kept.docx"
        put(kept, 50)
        return {
            str(f): {"system.ntfs_attrib_be": attrib_hex(CLOUD_FILE)},
            str(kept): {"system.ntfs_attrib_be": attrib_hex(LOCAL_PLACEHOLDER)},
            str(folder): {"system.ntfs_attrib_be": attrib_hex(REPARSE | 0x10)},
        }


class UnchangedWithoutCloudFlag(Base):
    """Behaviour that must hold both before and after the proposed change."""

    def test_default_output_has_no_cloud_section(self) -> None:
        sparse(self.root / "Users/u1/OneDrive/cloud.docx", 4000)
        code, d, _ = self.scan(cloud_env=None)
        self.assertEqual(code, 0)
        self.assertNotIn("cloud_only", d)

    def test_default_text_has_no_cloud_lines(self) -> None:
        sparse(self.root / "Users/u1/OneDrive/cloud.docx", 4000)
        code, out, _ = self.in_process(cloud_env=None)
        self.assertEqual(code, 0)
        self.assertNotIn("Cloud-only", out)
        self.assertNotIn("cloud", out.lower())

    def test_default_does_not_read_xattrs(self) -> None:
        put(self.root / "Users/u1/OneDrive/a.txt")
        self.scan(cloud_env=None)
        self.assertEqual(self.xattrs.calls, [])

    def test_cloud_env_off_values(self) -> None:
        put(self.root / "a.txt")
        for value in ("", "0", "false", "no"):
            with self.subTest(value=value):
                _, d, _ = self.scan(cloud_env=value)
                self.assertNotIn("cloud_only", d)

    def test_existing_counts_still_there(self) -> None:
        put(self.root / "Users/u1/Documents/a.docx", 100)
        _, d, _ = self.scan(cloud_env=None)
        self.assertEqual(d["user_profiles"]["count"], 1)
        self.assertEqual(d["categories"]["documents"], {"files": 1, "bytes": 100})

    def test_no_file_content_opened(self) -> None:
        tree = ast.parse(TOOL.read_text(encoding="utf-8"))
        opens = [
            n
            for n in ast.walk(tree)
            if isinstance(n, ast.Call) and isinstance(n.func, ast.Name) and n.func.id == "open"
        ]
        self.assertEqual(len(opens), 1)  # only /proc/self/mountinfo
        for node in ast.walk(tree):
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute):
                self.assertNotIn(node.func.attr, {"read_bytes", "read_text", "write_bytes"})

    def test_stdlib_only(self) -> None:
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

    def test_cli_default_unchanged_and_no_xattr_calls(self) -> None:
        table = self.cli_table()
        r, calls = self.run_cli("scan", str(self.root), "--json", table=table)
        self.assertNotIn("cloud_only", json.loads(r.stdout))
        self.assertEqual(r.returncode, 0)
        self.assertEqual(calls, [])


@needs_patch
class CertainDetection(Base):
    def onedrive(self) -> Path:
        folder = self.root / "Users/u1/OneDrive"
        folder.mkdir(parents=True)
        self.xattrs.set(folder, attrib=REPARSE | FILE_ATTRIBUTE_DIRECTORY, tag=TAG_CLOUD_7)
        return folder

    def test_recall_on_data_access(self) -> None:
        f = self.onedrive() / "cloud.docx"
        sparse(f, 5000)
        self.xattrs.set(f, attrib=CLOUD_FILE, tag=TAG_CLOUD_7)
        code, d, _ = self.scan()
        c = d["cloud_only"]
        self.assertEqual((c["certain_files"], c["certain_bytes"]), (1, 5000))
        self.assertEqual(c["heuristic_files"], 0)
        self.assertEqual(code, 1)
        self.assertIn("will not be copied", " ".join(c["warnings"]))

    def test_recall_on_open(self) -> None:
        f = self.onedrive() / "a.txt"
        put(f, 30)
        self.xattrs.set(f, attrib=REPARSE | RECALL_ON_OPEN)
        _, d, _ = self.scan()
        self.assertEqual(d["cloud_only"]["certain_files"], 1)

    def test_offline(self) -> None:
        f = self.onedrive() / "b.txt"
        put(f, 30)
        self.xattrs.set(f, attrib=REPARSE | OFFLINE)
        _, d, _ = self.scan()
        self.assertEqual(d["cloud_only"]["certain_files"], 1)

    def test_certain_even_when_blocks_are_allocated(self) -> None:
        # ntfs3 may report allocated blocks for a placeholder that reads as zeros.
        f = self.onedrive() / "c.bin"
        put(f, 8192)
        self.assertGreater(f.stat().st_blocks, 0)
        self.xattrs.set(f, attrib=CLOUD_FILE)
        _, d, _ = self.scan()
        self.assertEqual(d["cloud_only"]["certain_files"], 1)

    def test_hydrated_placeholder_not_counted(self) -> None:
        f = self.onedrive() / "kept.docx"
        put(f, 300)
        self.xattrs.set(f, attrib=LOCAL_PLACEHOLDER, tag=TAG_CLOUD_7)
        code, d, _ = self.scan()
        c = d["cloud_only"]
        self.assertEqual((c["certain_files"], c["heuristic_files"]), (0, 0))
        self.assertEqual(c["warnings"], [])
        self.assertEqual(code, 0)

    def test_unpinned_alone_not_counted(self) -> None:
        f = self.onedrive() / "unpinned.docx"
        put(f, 300)
        self.xattrs.set(f, attrib=REPARSE | UNPINNED, tag=TAG_CLOUD_7)
        _, d, _ = self.scan()
        self.assertEqual(d["cloud_only"]["certain_files"], 0)
        self.assertEqual(d["cloud_only"]["heuristic_files"], 0)

    def test_pinned_not_counted(self) -> None:
        f = self.onedrive() / "pinned.docx"
        put(f, 300)
        self.xattrs.set(f, attrib=REPARSE | PINNED, tag=TAG_CLOUD_7)
        _, d, _ = self.scan()
        self.assertEqual(d["cloud_only"]["certain_files"], 0)

    def test_sparse_file_with_attributes_not_counted(self) -> None:
        # A normal sparse file inside OneDrive whose attributes are readable.
        f = self.onedrive() / "vm-disk.img"
        sparse(f, 1 << 20)
        self.assertEqual(f.stat().st_blocks, 0)
        self.xattrs.set(f, attrib=PLAIN_FILE | 0x200)
        _, d, _ = self.scan()
        c = d["cloud_only"]
        self.assertEqual((c["certain_files"], c["heuristic_files"]), (0, 0))

    def test_sparse_hydrated_placeholder_not_counted(self) -> None:
        f = self.onedrive() / "holes.bin"
        sparse(f, 1 << 16)
        self.xattrs.set(f, attrib=LOCAL_PLACEHOLDER, tag=TAG_CLOUD_7)
        _, d, _ = self.scan()
        self.assertEqual(d["cloud_only"]["heuristic_files"], 0)

    def test_cloud_file_outside_onedrive_by_attributes(self) -> None:
        # Dropbox or another client with the same Files On-Demand attributes.
        f = self.root / "Users/u1/Sync/x.pdf"
        sparse(f, 700)
        self.xattrs.set(f, attrib=CLOUD_FILE)
        _, d, _ = self.scan()
        self.assertEqual(d["cloud_only"]["certain_files"], 1)

    def test_empty_cloud_file_counted_by_attributes(self) -> None:
        f = self.onedrive() / "empty.txt"
        put(f, 0)
        self.xattrs.set(f, attrib=CLOUD_FILE)
        _, d, _ = self.scan()
        self.assertEqual(d["cloud_only"]["certain_files"], 1)

    def test_directories_not_counted_as_files(self) -> None:
        folder = self.onedrive()
        self.xattrs.set(folder, attrib=REPARSE | OFFLINE | FILE_ATTRIBUTE_DIRECTORY)
        _, d, _ = self.scan()
        self.assertEqual(d["cloud_only"]["certain_files"], 0)

    def test_bytes_sum(self) -> None:
        folder = self.onedrive()
        for i, size in enumerate((100, 250, 650)):
            f = folder / f"f{i}.txt"
            sparse(f, size)
            self.xattrs.set(f, attrib=CLOUD_FILE)
        put(folder / "local.txt", 5)
        self.xattrs.set(folder / "local.txt", attrib=PLAIN_FILE)
        _, d, _ = self.scan()
        self.assertEqual(d["cloud_only"]["certain_files"], 3)
        self.assertEqual(d["cloud_only"]["certain_bytes"], 1000)

    def test_text_warning(self) -> None:
        f = self.onedrive() / "cloud.docx"
        sparse(f, 5000)
        self.xattrs.set(f, attrib=CLOUD_FILE)
        code, out, _ = self.in_process(cloud_env="1")
        self.assertEqual(code, 1)
        self.assertIn("Cloud-only files: 1 certain, 0 heuristic", out)
        self.assertIn("only in the cloud", out)
        self.assertIn("will not be copied", out)

    def test_bad_attribute_length_falls_back(self) -> None:
        f = self.onedrive() / "odd.txt"
        put(f, 40)
        self.xattrs.set(f, system__ntfs_attrib_be=b"\x00\x40")
        _, d, _ = self.scan()
        c = d["cloud_only"]
        self.assertEqual(c["certain_files"], 0)
        self.assertEqual(c["files_without_attributes"], 1)

    def test_attribute_errors_do_not_crash(self) -> None:
        folder = self.onedrive()
        for i, err in enumerate((errno.EOPNOTSUPP, errno.EACCES, errno.ENOTSUP)):
            f = folder / f"e{i}.txt"
            put(f, 40)
            self.xattrs.set(f, system__ntfs_attrib_be=OSError(err, "x"))
        code, d, _ = self.scan()
        self.assertIn(code, (0, 1))
        self.assertEqual(d["cloud_only"]["files_without_attributes"], 3)


@needs_patch
class HeuristicDetection(Base):
    def test_sparse_inside_onedrive_without_attributes(self) -> None:
        sparse(self.root / "Users/u1/OneDrive/Docs/cloud.docx", 5000)
        code, d, _ = self.scan()
        c = d["cloud_only"]
        self.assertEqual((c["heuristic_files"], c["heuristic_bytes"]), (1, 5000))
        self.assertEqual(c["certain_files"], 0)
        self.assertEqual(code, 1)
        self.assertIn("may be only in the cloud", " ".join(c["warnings"]))

    def test_onedrive_for_business_name(self) -> None:
        sparse(self.root / "Users/u1/OneDrive - ZqxvCorp/cloud.xlsx", 5000)
        _, d, _ = self.scan()
        self.assertEqual(d["cloud_only"]["heuristic_files"], 1)

    def test_case_insensitive_name(self) -> None:
        sparse(self.root / "Users/u1/ONEDRIVE/cloud.xlsx", 5000)
        _, d, _ = self.scan()
        self.assertEqual(d["cloud_only"]["heuristic_files"], 1)

    def test_similar_name_is_not_onedrive(self) -> None:
        sparse(self.root / "Users/u1/OneDriveBackup/sparse.img", 5000)
        sparse(self.root / "Users/u1/My OneDrive/sparse.img", 5000)
        code, d, _ = self.scan()
        self.assertEqual(d["cloud_only"]["heuristic_files"], 0)
        self.assertEqual(code, 0)

    def test_sparse_outside_onedrive_not_counted(self) -> None:
        sparse(self.root / "Users/u1/Documents/sparse.vhdx", 1 << 20)
        sparse(self.root / "sparse.img", 1 << 20)
        code, d, _ = self.scan()
        self.assertEqual(d["cloud_only"]["heuristic_files"], 0)
        self.assertEqual(code, 0)

    def test_non_sparse_inside_onedrive_not_counted(self) -> None:
        put(self.root / "Users/u1/OneDrive/local.txt", 5000)
        _, d, _ = self.scan()
        self.assertEqual(d["cloud_only"]["heuristic_files"], 0)

    def test_empty_file_inside_onedrive_not_counted(self) -> None:
        put(self.root / "Users/u1/OneDrive/empty.txt", 0)
        _, d, _ = self.scan()
        self.assertEqual(d["cloud_only"]["heuristic_files"], 0)

    def test_cloud_tag_on_sparse_file_outside_onedrive(self) -> None:
        f = self.root / "Users/u1/Sync/cloud.bin"
        sparse(f, 3000)
        self.xattrs.set(f, tag=TAG_CLOUD_F)
        _, d, _ = self.scan()
        self.assertEqual(d["cloud_only"]["heuristic_files"], 1)

    def test_cloud_tag_on_folder_marks_children(self) -> None:
        folder = self.root / "Users/u1/Sync"
        sparse(folder / "deep/cloud.bin", 3000)
        self.xattrs.set(folder, tag=TAG_CLOUD)
        _, d, _ = self.scan()
        self.assertEqual(d["cloud_only"]["heuristic_files"], 1)

    def test_other_reparse_tag_not_cloud(self) -> None:
        for i, tag in enumerate((TAG_SYMLINK, TAG_MOUNT_POINT, TAG_WSL, 0x9000001B)):
            f = self.root / f"Other{i}/sparse.bin"
            sparse(f, 3000)
            self.xattrs.set(f, tag=tag)
        _, d, _ = self.scan()
        self.assertEqual(d["cloud_only"]["heuristic_files"], 0)

    def test_cloud_tag_but_data_present_not_counted(self) -> None:
        f = self.root / "Users/u1/Sync/kept.bin"
        put(f, 3000)
        self.xattrs.set(f, tag=TAG_CLOUD_7)
        _, d, _ = self.scan()
        self.assertEqual(d["cloud_only"]["heuristic_files"], 0)

    def test_short_or_huge_reparse_data_ignored(self) -> None:
        f1 = self.root / "A/sparse.bin"
        sparse(f1, 3000)
        self.xattrs.set(f1, system__ntfs_reparse_data=b"\x1a\x00")
        f2 = self.root / "B/sparse.bin"
        sparse(f2, 3000)
        self.xattrs.set(
            f2,
            system__ntfs_reparse_data=TAG_CLOUD.to_bytes(4, "little") + b"\0" * (20 * 1024),
        )
        _, d, _ = self.scan()
        self.assertEqual(d["cloud_only"]["heuristic_files"], 0)

    def test_all_cloud_tag_variants(self) -> None:
        for i in range(16):
            self.assertTrue(wdi.is_cloud_tag(0x9000001A | (i << 12)))
        for tag in (0x9000001B, 0x8000001A, 0x9000000A, 0xA000000C):
            self.assertFalse(wdi.is_cloud_tag(tag))

    def test_onedrive_name_function(self) -> None:
        for name in ("OneDrive", "onedrive", "OneDrive - Contoso", "OneDrive -"):
            self.assertTrue(wdi.is_onedrive_name(name), name)
        for name in ("OneDriveBackup", "My OneDrive", "OneDriveX", "Drive"):
            self.assertFalse(wdi.is_onedrive_name(name), name)


@needs_patch
class UnreadableCloudFolders(Base):
    def test_ntfs3g_cloud_link_with_tag(self) -> None:
        (self.root / "Users/u1").mkdir(parents=True)
        (self.root / "Users/u1/OneDrive").symlink_to("unsupported reparse tag 0x9000701a")
        code, d, _ = self.scan()
        c = d["cloud_only"]
        self.assertEqual(c["unreadable_cloud_folders"], 1)
        self.assertEqual(code, 1)
        self.assertIn("not visible", " ".join(c["warnings"]))
        self.assertEqual(d["walk"]["links_not_followed"], 1)

    def test_old_link_text_without_tag(self) -> None:
        (self.root / "Users/u1").mkdir(parents=True)
        (self.root / "Users/u1/OneDrive").symlink_to("unsupported reparse point")
        code, d, _ = self.scan()
        c = d["cloud_only"]
        self.assertEqual(c["unreadable_cloud_folders"], 0)
        self.assertEqual(c["unreadable_reparse_links"], 1)
        self.assertEqual(code, 1)
        self.assertIn("tag unknown", " ".join(c["warnings"]))

    def test_link_with_non_cloud_tag(self) -> None:
        (self.root / "wsl").symlink_to("unsupported reparse tag 0x80000021")
        _, d, _ = self.scan()
        c = d["cloud_only"]
        self.assertEqual(c["unreadable_cloud_folders"], 0)
        self.assertEqual(c["unreadable_reparse_links"], 1)

    def test_ordinary_links_ignored(self) -> None:
        outside = self.tmp / "outside"
        put(outside / "cloud.docx", 10)
        (self.root / "link").symlink_to(outside)
        (self.root / "broken").symlink_to(self.root / "nowhere")
        (self.root / "loop").symlink_to(self.root / "loop")
        code, d, _ = self.scan()
        c = d["cloud_only"]
        self.assertEqual(c["unreadable_cloud_folders"], 0)
        self.assertEqual(c["unreadable_reparse_links"], 0)
        self.assertEqual(code, 0)

    def test_links_inside_cloud_folder_not_followed(self) -> None:
        outside = self.tmp / "outside"
        f = outside / "cloud.docx"
        sparse(f, 100)
        self.xattrs.set(f, attrib=CLOUD_FILE)
        folder = self.root / "Users/u1/OneDrive"
        folder.mkdir(parents=True)
        (folder / "out").symlink_to(outside)
        _, d, _ = self.scan()
        self.assertEqual(d["cloud_only"]["certain_files"], 0)


@needs_patch
class CommandLineAndPrivacy(Base):
    def test_cli_option(self) -> None:
        table = self.cli_table()
        r, calls = self.run_cli("scan", str(self.root), "--json", "--cloud-only", table=table)
        d = json.loads(r.stdout)
        self.assertEqual(d["cloud_only"]["certain_files"], 1)
        self.assertEqual(r.returncode, 1)
        self.assertIn("system.ntfs_attrib_be", calls)

    def test_cli_env_flag(self) -> None:
        table = self.cli_table()
        r, _ = self.run_cli("scan", str(self.root), "--json", cloud_env="1", table=table)
        self.assertEqual(json.loads(r.stdout)["cloud_only"]["certain_files"], 1)

    def test_no_names_in_output(self) -> None:
        table = self.cli_table()
        (self.root / "Users/QqlvPrivate/Dropbox").symlink_to("unsupported reparse tag 0x9000501a")
        for extra in ((), ("--json",)):
            with self.subTest(extra=extra):
                r, _ = self.run_cli("scan", str(self.root), *extra, "--cloud-only", table=table)
                out = r.stdout + r.stderr
                for name in SECRET_NAMES + ["Dropbox", "kept.docx"]:
                    self.assertNotIn(name, out)
                self.assertIn("will not be copied", out)

    def test_never_writes(self) -> None:
        table = self.cli_table()

        def snapshot() -> dict:
            result = {}
            for d, dirs, files in os.walk(self.root):
                for n in dirs + files:
                    p = Path(d) / n
                    st = p.lstat()
                    result[str(p)] = (st.st_mtime_ns, st.st_size, st.st_mode)
            return result

        before = snapshot()
        r, _ = self.run_cli("scan", str(self.root), "--cloud-only", table=table)
        self.assertEqual(r.returncode, 1, r.stderr)
        self.assertEqual(before, snapshot())
        self.assertEqual(
            sorted(x.name for x in self.tmp.iterdir() if x.name != "site"),
            ["calls.json", "disk", "table.json"],
        )

    def test_help_lists_option(self) -> None:
        r, _ = self.run_cli("--help")
        self.assertEqual(r.returncode, 0)
        self.assertIn("--cloud-only", r.stdout)

    def test_cloud_env_reader(self) -> None:
        self.assertTrue(wdi.cloud_enabled({"VILNA_WINDOWS_DISK_CLOUD_ONLY": "yes"}))
        self.assertFalse(wdi.cloud_enabled({}))

    def test_limits_still_apply(self) -> None:
        for i in range(50):
            sparse(self.root / "Users/u1/OneDrive" / f"f{i}.txt", 100)
        code, d, _ = self.scan("--max-entries", "10")
        self.assertEqual(code, 1)
        self.assertIn("entries", d["walk"]["stopped_by"])
        self.assertLessEqual(d["cloud_only"]["heuristic_files"], 10)


if __name__ == "__main__":
    unittest.main()
