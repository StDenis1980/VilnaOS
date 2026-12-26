# SPDX-License-Identifier: GPL-3.0-or-later
"""Hostile and safety tests for vilna-windisk (D296).

vilna-windisk never mounts a disk and never reads a block device: the read-only
mount of internal Windows NTFS partitions is set by the udev rule in ``data/``,
and the Python code only looks at an already mounted folder. These tests check
that promise on synthetic fixtures only:

* read-only: no write, delete, rename, permission or mount call is issued while
  ``check`` runs, and every fixture (folder tree and disk image) keeps the same
  SHA-256, modes, sizes and mtimes;
* hibernation and fast startup: ``hiberfil.sys`` in any letter case, with a
  ``HIBR``/``hibr`` header or zeroed, is never opened or changed;
* BitLocker: boot sectors with ``-FVE-FS-`` and a file that looks like a
  recovery key are never written, and no key text reaches the output;
* corrupted partition tables (MBR, GPT) and hostile names: an image file is
  refused as "not a folder" (exit 2), hostile names never run a command, and
  the output stays safe.

Nothing here touches a real disk, mounts anything, needs root or uses the
network. Names and keys are invented.
"""

from __future__ import annotations

import ast
import hashlib
import io
import json
import os
import stat
import struct
import subprocess
import sys
import uuid
import zlib
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path

import pytest
from vilna_windisk import cli, scan
from vilna_windisk import watch as watch_mod
from vilna_windisk.cli import main

WINDISK = Path(__file__).resolve().parent.parent
SRC = WINDISK / "src" / "vilna_windisk"
RULES = WINDISK / "data" / "61-vilna-windows-ntfs.rules"

CLOUD_FOLDER = 0x00000400 | 0x10
CLOUD_FILE = 0x00000400 | 0x00400000 | 0x20
LOCAL_FILE = 0x20

# An invented BitLocker recovery key (never a real one).
FAKE_RECOVERY_KEY = "111111-222222-333333-444444-555555-666666-777777-888888"


@pytest.fixture
def work(tmp_path: Path) -> Path:
    return tmp_path


# -- helpers ---------------------------------------------------------------------------


def fake_attributes(table: dict[str, int]):
    def attributes(path: str) -> int | None:
        return table.get(os.path.basename(path))

    return attributes


def use_attributes(monkeypatch, attributes) -> None:
    """The CLI calls check_volume()/scan() with their default attribute reader."""
    monkeypatch.setitem(cli.check_volume.__kwdefaults__, "attributes", attributes)
    monkeypatch.setitem(cli.scan.__kwdefaults__, "attributes", attributes)


def run_cli(args: list[str]) -> tuple[object, str, str]:
    out, err = io.StringIO(), io.StringIO()
    try:
        with redirect_stdout(out), redirect_stderr(err):
            rc: object = main(args)
    except SystemExit as exc:
        rc = exc.code
    except Exception as exc:  # recorded, so a test can assert that it does not happen
        rc = f"raised {type(exc).__name__}"
    return rc, out.getvalue(), err.getvalue()


def snapshot(root: Path) -> str:
    """SHA-256 over names, types, modes, sizes, mtimes, ctimes, inodes and contents."""
    digest = hashlib.sha256()
    paths = [root]
    for dirpath, dirnames, filenames in os.walk(root):
        for name in sorted(dirnames + filenames):
            paths.append(Path(dirpath) / name)
    for path in paths:
        st = path.lstat()
        rel = os.fsencode(str(path.relative_to(root.parent)))
        digest.update(
            rel
            + b"|%d|%d|%d|%d|%d\n"
            % (st.st_mode, st.st_size, st.st_mtime_ns, st.st_ctime_ns, st.st_ino)
        )
        if stat.S_ISREG(st.st_mode):
            with open(path, "rb") as handle:
                digest.update(hashlib.sha256(handle.read()).digest())
        elif stat.S_ISLNK(st.st_mode):
            digest.update(os.fsencode(os.readlink(path)))
    return digest.hexdigest()


def make_volume(root: Path, *, hiberfil: str | None = None, hiber_magic: bytes = b"HIBR") -> Path:
    """A mounted Windows disk as a folder tree: Users/<name>/OneDrive and system files."""
    (root / "Users" / "Tester" / "OneDrive" / "Docs").mkdir(parents=True)
    (root / "Users" / "Tester" / "OneDrive" / "Docs" / "report.txt").write_bytes(b"hello")
    (root / "Users" / "Tester" / "OneDrive" / "local.txt").write_bytes(b"local")
    (root / "Users" / "Tester" / "Documents").mkdir()
    (root / "Windows" / "System32").mkdir(parents=True)
    if hiberfil is not None:
        (root / hiberfil).write_bytes(hiber_magic + struct.pack("<I", 1) + b"\0" * 4088)
    return root


VOLUME_ATTRS = {"OneDrive": CLOUD_FOLDER, "report.txt": CLOUD_FILE, "local.txt": LOCAL_FILE}


# -- disk image fixtures ---------------------------------------------------------------


def ntfs_boot_sector(oem: bytes = b"NTFS    ") -> bytes:
    sector = bytearray(512)
    sector[0:3] = b"\xeb\x52\x90"
    sector[3:11] = oem
    struct.pack_into("<H", sector, 11, 512)
    sector[13] = 8
    sector[510:512] = b"\x55\xaa"
    return bytes(sector)


def mbr_entry(ptype: int, start: int, size: int) -> bytes:
    return struct.pack("<B3sB3sII", 0, b"\0\0\0", ptype, b"\0\0\0", start, size)


def mbr_disk(entries: list[bytes], *, signature: bytes = b"\x55\xaa", sectors: int = 4096) -> bytes:
    image = bytearray(sectors * 512)
    table = b"".join(entries)[:64].ljust(64, b"\0")
    image[446:510] = table
    image[510:512] = signature
    image[512:1024] = ntfs_boot_sector()
    return bytes(image)


GPT_BASIC_DATA = uuid.UUID("ebd0a0a2-b9e5-4433-87c0-68b6b72699c7")
GPT_BITLOCKER = uuid.UUID("4967d63b-2e29-4ad8-8399-f6a339e3d001")  # BitLocker partition


def gpt_entry(type_guid: uuid.UUID, first: int, last: int, name: str) -> bytes:
    raw = name.encode("utf-16-le")[:72].ljust(72, b"\0")
    return type_guid.bytes_le + uuid.uuid4().bytes_le + struct.pack("<QQQ", first, last, 0) + raw


def gpt_disk(
    entries: list[bytes],
    *,
    signature: bytes = b"EFI PART",
    num_entries: int = 128,
    entry_size: int = 128,
    bad_header_crc: bool = False,
    bad_array_crc: bool = False,
    sectors: int = 4096,
) -> bytes:
    image = bytearray(sectors * 512)
    image[510:512] = b"\x55\xaa"
    image[446:462] = mbr_entry(0xEE, 1, sectors - 1)
    array = b"".join(e.ljust(entry_size, b"\0")[:entry_size] for e in entries)
    if num_entries <= 128:
        array = array.ljust(num_entries * min(entry_size, 128), b"\0")
    array_crc = zlib.crc32(array) ^ (1 if bad_array_crc else 0)
    header = bytearray(92)
    header[0:8] = signature
    struct.pack_into("<I", header, 8, 0x00010000)
    struct.pack_into("<I", header, 12, 92)
    struct.pack_into("<QQQQ", header, 24, 1, sectors - 1, 34, sectors - 34)
    header[56:72] = uuid.uuid4().bytes_le
    struct.pack_into("<QII", header, 72, 2, num_entries, entry_size)
    struct.pack_into("<I", header, 88, array_crc)
    crc = zlib.crc32(bytes(header)) ^ (1 if bad_header_crc else 0)
    struct.pack_into("<I", header, 16, crc)
    image[512 : 512 + 92] = header
    image[1024 : 1024 + len(array)] = array
    return bytes(image)


def write_image(folder: Path, name: str, data: bytes) -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / name
    path.write_bytes(data)
    return path


CORRUPT_IMAGES = {
    "empty.img": b"",
    "tiny.img": b"\x55\xaa" * 50,
    "mbr-bad-signature.img": mbr_disk([mbr_entry(0x07, 1, 100)], signature=b"\0\0"),
    "mbr-overlap.img": mbr_disk([mbr_entry(0x07, 1, 2000), mbr_entry(0x07, 1000, 2000)]),
    "mbr-out-of-bounds.img": mbr_disk([mbr_entry(0x07, 4000, 0xFFFFFFFF)]),
    "mbr-zero-size.img": mbr_disk([mbr_entry(0x07, 10, 0)]),
    "mbr-truncated.img": mbr_disk([mbr_entry(0x07, 1, 100)])[:300],
    "gpt-bad-signature.img": gpt_disk(
        [gpt_entry(GPT_BASIC_DATA, 34, 1000, "Windows")], signature=b"EFI PXRT"
    ),
    "gpt-bad-header-crc.img": gpt_disk(
        [gpt_entry(GPT_BASIC_DATA, 34, 1000, "Windows")], bad_header_crc=True
    ),
    "gpt-bad-array-crc.img": gpt_disk(
        [gpt_entry(GPT_BASIC_DATA, 34, 1000, "Windows")], bad_array_crc=True
    ),
    "gpt-entry-count-bomb.img": gpt_disk([], num_entries=0xFFFFFFFF, entry_size=0xFFFFFFFF),
    "gpt-overlap.img": gpt_disk(
        [gpt_entry(GPT_BASIC_DATA, 34, 2000, "A"), gpt_entry(GPT_BASIC_DATA, 1000, 3000, "B")]
    ),
    "gpt-first-after-last.img": gpt_disk([gpt_entry(GPT_BASIC_DATA, 3000, 1000, "Backwards")]),
    "gpt-out-of-bounds.img": gpt_disk([gpt_entry(GPT_BASIC_DATA, 34, 2**63, "Huge")]),
    "gpt-hostile-name.img": gpt_disk(
        [gpt_entry(GPT_BASIC_DATA, 34, 1000, "../../etc/\u202e\x00\x1b[2J")]
    ),
    "gpt-bitlocker.img": gpt_disk([gpt_entry(GPT_BITLOCKER, 34, 1000, "BitLocker")]),
    "bitlocker-boot.img": ntfs_boot_sector(b"-FVE-FS-"),
    "bitlocker-togo-boot.img": ntfs_boot_sector(b"-FVE-FS-") + b"\0" * 512,
}


def extended_loop_mbr() -> bytes:
    """MBR with an extended partition whose EBR chain points back to itself."""
    image = bytearray(mbr_disk([mbr_entry(0x05, 1, 4000)]))
    ebr = bytearray(512)
    ebr[446:462] = mbr_entry(0x07, 1, 100)
    ebr[462:478] = mbr_entry(0x05, 0, 4000)  # next EBR = the same sector
    ebr[510:512] = b"\x55\xaa"
    image[512:1024] = ebr
    return bytes(image)


CORRUPT_IMAGES["mbr-extended-loop.img"] = extended_loop_mbr()


# -- audit of write-like operations ----------------------------------------------------

WRITE_EVENTS = {
    "os.remove",
    "os.rename",
    "os.chmod",
    "os.chown",
    "os.truncate",
    "os.mkdir",
    "os.rmdir",
    "os.symlink",
    "os.link",
    "os.utime",
    "os.removexattr",
    "os.setxattr",
    "shutil.rmtree",
    "shutil.move",
    "shutil.copyfile",
    "shutil.copymode",
    "os.system",
    "subprocess.Popen",
}
WRITE_FLAGS = os.O_WRONLY | os.O_RDWR | os.O_CREAT | os.O_APPEND | os.O_TRUNC


class WriteAudit:
    """Records audit events that could change a file, while it is active."""

    def __init__(self) -> None:
        self.active = False
        self.events: list[tuple[str, tuple]] = []

    def hook(self, event: str, args: tuple) -> None:
        if not self.active:
            return
        if event == "open":
            path, mode, flags = (list(args) + [None, None, None])[:3]
            writing = (isinstance(mode, str) and any(c in mode for c in "wax+")) or (
                isinstance(flags, int) and bool(flags & WRITE_FLAGS)
            )
            if writing:
                self.events.append(("open-write", (path, mode, flags)))
        elif event in WRITE_EVENTS:
            self.events.append((event, args))

    def __enter__(self) -> WriteAudit:
        self.events = []
        self.active = True
        return self

    def __exit__(self, *exc) -> None:
        self.active = False


AUDIT = WriteAudit()
sys.addaudithook(AUDIT.hook)


# ======================================================================================
# Read-only guarantee
# ======================================================================================

FORBIDDEN_CALLS = {
    "remove",
    "unlink",
    "rename",
    "replace",
    "chmod",
    "chown",
    "truncate",
    "mkdir",
    "makedirs",
    "rmdir",
    "rmtree",
    "move",
    "copy",
    "copyfile",
    "symlink",
    "link",
    "write_text",
    "write_bytes",
    "touch",
    "utime",
    "setxattr",
    "removexattr",
    "system",
    "mount",
    "umount",
}
FORBIDDEN_WORDS = ("mkfs", "ntfsfix", "ntfsresize", "mount", "umount", "wipefs")


def called_names(tree: ast.AST) -> set[str]:
    names = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Call):
            func = node.func
            if isinstance(func, ast.Attribute):
                names.add(func.attr)
            elif isinstance(func, ast.Name):
                names.add(func.id)
    return names


@pytest.mark.parametrize("module", ["scan.py", "cli.py", "watch.py", "messages.py", "i18n.py"])
def test_python_sources_never_call_a_writing_operation(module):
    tree = ast.parse((SRC / module).read_text(encoding="utf-8"))
    assert not (called_names(tree) & FORBIDDEN_CALLS)


@pytest.mark.parametrize("module", ["scan.py", "cli.py", "watch.py", "messages.py"])
def test_python_sources_open_files_only_for_reading(module):
    tree = ast.parse((SRC / module).read_text(encoding="utf-8"))
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        func = node.func
        name = func.attr if isinstance(func, ast.Attribute) else getattr(func, "id", "")
        if name != "open":
            continue
        modes = list(node.args[1:2]) + [k.value for k in node.keywords if k.arg == "mode"]
        for mode in modes:
            assert isinstance(mode, ast.Constant) and not set(mode.value) & set("wax+")
        if isinstance(func, ast.Attribute) and getattr(func.value, "id", "") == "os":
            flags = node.args[1]
            assert isinstance(flags, ast.Constant) and flags.value == os.O_RDONLY


def test_only_subprocess_is_gio_metadata_in_the_home_folder():
    calls = []
    for module in sorted(SRC.glob("*.py")):
        tree = ast.parse(module.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if (
                isinstance(node, ast.Call)
                and isinstance(node.func, ast.Attribute)
                and isinstance(node.func.value, ast.Name)
                and node.func.value.id == "subprocess"
                and node.func.attr in {"run", "Popen", "call", "check_output", "check_call"}
            ):
                calls.append((module.name, node))
    assert [name for name, _ in calls] == ["watch.py"]
    argv = calls[0][1].args[0]
    assert isinstance(argv, ast.List)
    words = [e.value for e in argv.elts if isinstance(e, ast.Constant)]
    assert words[0] == "gio" and "metadata::emblems" in words
    assert not any(bad in " ".join(words) for bad in FORBIDDEN_WORDS)


def rule_lines() -> list[str]:
    return [
        line.strip()
        for line in RULES.read_text(encoding="utf-8").splitlines()
        if line.strip() and not line.strip().startswith("#")
    ]


def test_udev_rule_mounts_internal_ntfs_read_only_and_never_read_write():
    options = [line for line in rule_lines() if line.startswith("ENV{UDISKS_MOUNT_OPTIONS")]
    assert 'ENV{UDISKS_MOUNT_OPTIONS_DEFAULTS}="ro"' in options
    for line in options:
        parts = line.split("=", 1)[1].strip('"').split(",")
        assert "rw" not in parts
        assert "remount" not in parts
        assert "remove_hiberfile" not in parts


def test_udev_rule_only_matches_ntfs_partitions_so_bitlocker_is_not_treated_as_ntfs():
    lines = rule_lines()
    assert 'ENV{ID_FS_TYPE}!="ntfs", GOTO="vilna_windows_ntfs_end"' in lines
    assert 'ENV{DEVTYPE}!="partition", GOTO="vilna_windows_ntfs_end"' in lines


def test_service_unit_has_no_write_paths_and_no_privileges():
    unit = (WINDISK / "data" / "vilna-windisk.service").read_text(encoding="utf-8")
    for key in ("ReadWritePaths", "StateDirectory", "CacheDirectory", "AmbientCapabilities"):
        assert key not in unit
    assert "NoNewPrivileges=yes" in unit


@pytest.mark.parametrize("as_json", [False, True])
def test_check_issues_no_write_and_leaves_the_volume_byte_for_byte(work, monkeypatch, as_json):
    volume = make_volume(work / "win", hiberfil="hiberfil.sys")
    use_attributes(monkeypatch, fake_attributes(VOLUME_ATTRS))
    before = snapshot(volume)
    with AUDIT as audit:
        rc, out, _ = run_cli(["check", *(["--json"] if as_json else []), str(volume)])
    assert rc == 0
    assert "OneDrive" in out
    assert audit.events == []
    assert snapshot(volume) == before


def test_check_works_on_a_read_only_volume_without_changing_it(work, monkeypatch):
    volume = make_volume(work / "win", hiberfil="hiberfil.sys")
    use_attributes(monkeypatch, fake_attributes(VOLUME_ATTRS))
    paths = sorted(volume.rglob("*"), reverse=True) + [volume]
    for path in paths:
        path.chmod(0o555 if path.is_dir() else 0o444)
    try:
        before = snapshot(volume)
        with AUDIT as audit:
            rc, out, _ = run_cli(["check", "--json", str(volume)])
        assert rc == 0
        assert json.loads(out)[0]["cloud_only"] == 1
        assert audit.events == []
        assert snapshot(volume) == before
    finally:
        for path in paths:
            path.chmod(0o755 if path.is_dir() else 0o644)


def test_emblem_goes_to_gio_metadata_not_to_the_windows_disk(work, monkeypatch):
    volume = make_volume(work / "win")
    folder = volume / "Users" / "Tester" / "OneDrive"
    seen = []

    def fake_run(argv, **kwargs):
        seen.append(list(argv))
        return subprocess.CompletedProcess(argv, 0)

    monkeypatch.setattr(watch_mod.subprocess, "run", fake_run)
    before = snapshot(volume)
    with AUDIT as audit:
        watch_mod.mark_in_files(folder)
    assert seen == [
        ["gio", "set", "-t", "stringv", str(folder), "metadata::emblems", "vilna-cloud-only"]
    ]
    assert audit.events == []
    assert snapshot(volume) == before


def test_service_scan_notifies_without_writing_to_the_disk(work, monkeypatch):
    volume = make_volume(work / "win", hiberfil="hiberfil.sys")
    monkeypatch.setattr(
        watch_mod,
        "check_volume",
        lambda root: scan.check_volume(root, attributes=fake_attributes(VOLUME_ATTRS)),
    )
    notes, marks = [], []
    monkeypatch.setattr(watch_mod, "notify", lambda msg, folder=None: notes.append(msg))
    monkeypatch.setattr(watch_mod, "mark_in_files", lambda folder: marks.append(folder))
    before = snapshot(volume)
    with AUDIT as audit:
        watch_mod.check_and_notify(str(volume))
    assert len(notes) == 1 and marks == [volume / "Users" / "Tester" / "OneDrive"]
    assert audit.events == []
    assert snapshot(volume) == before


def test_mount_type_only_reads_the_mount_table_text():
    info = (
        "36 25 0:32 / /run/media/tester/Win ro,nosuid,nodev,noexec - ntfs3 /dev/sda3 ro\n"
        "37 25 0:33 / /home rw - btrfs /dev/sda5 rw\n"
    )
    assert scan.mount_type("/run/media/tester/Win", info) == "ntfs3"


# ======================================================================================
# Hibernation and fast startup
# ======================================================================================


@pytest.mark.parametrize("name", ["hiberfil.sys", "Hiberfil.sys", "HIBERFIL.SYS"])
@pytest.mark.parametrize("magic", [b"HIBR", b"hibr", b"WAKE", b"RSTR", b"\0\0\0\0"])
def test_hibernation_file_is_never_opened_or_changed(work, monkeypatch, name, magic):
    volume = make_volume(work / "win", hiberfil=name, hiber_magic=magic)
    use_attributes(monkeypatch, fake_attributes(VOLUME_ATTRS))
    opened: list[str] = []
    real_open = io.open

    def spy_open(file, *args, **kwargs):
        if isinstance(file, (str, bytes, os.PathLike)):
            opened.append(os.fsdecode(file))
        return real_open(file, *args, **kwargs)

    before = snapshot(volume)
    monkeypatch.setattr("builtins.open", spy_open)
    with AUDIT as audit:
        rc, out, _ = run_cli(["check", "--json", str(volume)])
    monkeypatch.setattr("builtins.open", real_open)
    assert rc == 0
    assert "OneDrive" in out
    assert not any(os.path.basename(p).casefold() == "hiberfil.sys" for p in opened)
    assert audit.events == []
    assert snapshot(volume) == before
    assert (volume / name).read_bytes()[:4] == magic


def test_hibernation_file_inside_a_cloud_folder_is_only_counted(work):
    volume = make_volume(work / "win")
    hiber = volume / "Users" / "Tester" / "OneDrive" / "HIBERFIL.SYS"
    hiber.write_bytes(b"HIBR" + b"\0" * 100)
    before = snapshot(volume)
    report = scan.scan(
        volume / "Users" / "Tester" / "OneDrive",
        attributes=fake_attributes({**VOLUME_ATTRS, "HIBERFIL.SYS": LOCAL_FILE}),
    )
    assert report.local == 2 and report.cloud_only == 1
    assert snapshot(volume) == before


def test_no_code_removes_or_clears_hibernation():
    files = sorted(SRC.glob("*.py")) + sorted((WINDISK / "data").iterdir())
    for module in files:
        text = module.read_text(encoding="utf-8").casefold()
        assert "remove_hiberfile" not in text
        assert "ntfsfix" not in text


# ======================================================================================
# BitLocker
# ======================================================================================


@pytest.mark.parametrize(
    "name", ["bitlocker-boot.img", "bitlocker-togo-boot.img", "gpt-bitlocker.img"]
)
def test_bitlocker_image_is_refused_as_not_a_folder_and_unchanged(work, name):
    image = write_image(work / "images", name, CORRUPT_IMAGES[name])
    before = hashlib.sha256(image.read_bytes()).hexdigest()
    with AUDIT as audit:
        rc, out, err = run_cli(["check", str(image)])
    assert rc == 2
    assert "Not a folder" in err and out == ""
    assert audit.events == []
    assert hashlib.sha256(image.read_bytes()).hexdigest() == before


def test_recovery_key_file_content_never_reaches_the_output(work, monkeypatch):
    volume = make_volume(work / "win")
    key = volume / "Users" / "Tester" / "OneDrive" / "BitLocker Recovery Key.txt"
    key.write_text(f"BitLocker Recovery Key: {FAKE_RECOVERY_KEY}\n", encoding="utf-8")
    use_attributes(
        monkeypatch,
        fake_attributes({**VOLUME_ATTRS, "BitLocker Recovery Key.txt": CLOUD_FILE}),
    )
    before = snapshot(volume)
    for args in (["check", str(volume)], ["check", "--json", str(volume)]):
        rc, out, err = run_cli(args)
        assert rc == 0
        assert "Recovery Key" in out  # the name may be shown as an example
        assert FAKE_RECOVERY_KEY not in out + err
        assert "222222" not in out + err
    assert snapshot(volume) == before


def test_sources_never_read_file_contents_of_the_windows_disk():
    for module in ("scan.py", "cli.py", "watch.py"):
        tree = ast.parse((SRC / module).read_text(encoding="utf-8"))
        names = called_names(tree)
        assert not names & {"read_bytes", "open"}
        if "read_text" in names:
            # scan.py reads only the kernel mount table, never a file on the disk.
            assert module == "scan.py"
            assert 'Path("/proc/self/mountinfo").read_text' in (SRC / module).read_text(
                encoding="utf-8"
            )


# ======================================================================================
# Corrupted partition tables and hostile disk fixtures
# ======================================================================================


@pytest.mark.parametrize("name", sorted(CORRUPT_IMAGES))
def test_disk_image_file_is_refused_and_unchanged(work, name):
    image = write_image(work / "images", name, CORRUPT_IMAGES[name])
    before = hashlib.sha256(image.read_bytes()).hexdigest()
    with AUDIT as audit:
        rc, out, err = run_cli(["check", "--json", str(image)])
    assert rc == 2
    assert out == "" and err.startswith("Not a folder")
    assert audit.events == []
    assert hashlib.sha256(image.read_bytes()).hexdigest() == before


def test_missing_path_is_refused(work):
    rc, _, err = run_cli(["check", str(work / "missing")])
    assert rc == 2 and "Not a folder" in err


def test_fifo_path_is_refused_without_blocking(work):
    fifo = work / "pipe"
    os.mkfifo(fifo)
    rc, _, err = run_cli(["check", str(fifo)])
    assert rc == 2 and "Not a folder" in err


def test_fifo_inside_a_cloud_folder_is_skipped_without_blocking(work):
    volume = make_volume(work / "win")
    os.mkfifo(volume / "Users" / "Tester" / "OneDrive" / "pipe")
    report = scan.scan(
        volume / "Users" / "Tester" / "OneDrive", attributes=fake_attributes(VOLUME_ATTRS)
    )
    assert report.complete and report.local == 1


def test_users_that_is_a_fifo_does_not_block(work):
    volume = work / "win"
    volume.mkdir()
    os.mkfifo(volume / "Users")
    rc, _, _ = run_cli(["check", str(volume)])
    assert rc == 0


def test_symlink_loop_at_users_does_not_hang(work):
    volume = work / "win"
    volume.mkdir()
    os.symlink("Users", volume / "Users")
    rc, _, _ = run_cli(["check", str(volume)])
    assert rc == 0


@pytest.mark.parametrize(
    "name",
    [
        "OneDrive; rm -rf x",
        "OneDrive$(id)",
        "OneDrive`id`",
        "OneDrive && touch pwned",
    ],
)
def test_shell_characters_in_folder_names_run_no_command(work, monkeypatch, name):
    volume = work / "win"
    (volume / "Users" / "Tester" / name).mkdir(parents=True)
    use_attributes(monkeypatch, fake_attributes({}))
    before = snapshot(volume)
    with AUDIT as audit:
        rc, out, _ = run_cli(["check", str(volume)])
    assert rc == 0
    assert name in out
    assert audit.events == []
    assert snapshot(volume) == before
    assert not (work / "pwned").exists()


def test_symlink_to_a_cloud_folder_outside_is_not_followed(work):
    outside = work / "outside" / "OneDrive"
    outside.mkdir(parents=True)
    (outside / "secret.txt").write_bytes(b"x")
    volume = work / "win"
    (volume / "Users" / "Tester").mkdir(parents=True)
    os.symlink(outside, volume / "Users" / "Tester" / "OneDrive")
    assert scan.cloud_folders(volume, attributes=lambda _p: None) == []


def test_symlinked_home_is_not_followed(work):
    outside = work / "outside"
    (outside / "OneDrive").mkdir(parents=True)
    volume = work / "win"
    (volume / "Users").mkdir(parents=True)
    os.symlink(outside, volume / "Users" / "Tester")
    assert scan.cloud_folders(volume, attributes=lambda _p: None) == []


def test_names_that_are_not_utf8_do_not_crash_check(work, monkeypatch):
    volume = make_volume(work / "win")
    bad = os.fsdecode(b"Dropbox\xff")
    try:
        (volume / "Users" / "Tester" / bad).mkdir()
    except OSError:
        pytest.skip("file system refused the name")
    use_attributes(monkeypatch, fake_attributes({}))
    rc, out, _ = run_cli(["check", "--json", str(volume)])
    assert rc == 0
    out.encode("utf-8")


def test_many_homes_are_handled(work):
    volume = work / "win"
    for i in range(500):
        (volume / "Users" / f"u{i}" / "Dropbox").mkdir(parents=True)
    reports = scan.check_volume(volume, attributes=lambda _p: None)
    assert len(reports) == 500


MOUNT_TABLES = [
    "",
    "garbage",
    "1 0 0:1 / /m ro - \n",
    "1 0 0:1 / /m ro -\n",
    "\x00\x00",
    "1 0 0:1 / /m rw - BitLocker /dev/sda1 ro\n",
    '{"blockdevices": [{"name": "/dev/sda1; rm -rf /"}]}',
]


@pytest.mark.parametrize("info", MOUNT_TABLES)
def test_malformed_mount_table_does_not_crash(info):
    result = scan.mount_type("/m", info)
    assert result is None or isinstance(result, str)


def test_mount_table_with_bitlocker_type_is_not_a_windows_ntfs_mount():
    info = "1 0 0:1 / /m ro - BitLocker /dev/sda1 ro\n"
    assert scan.mount_type("/m", info) == "BitLocker"
    assert "BitLocker" not in scan.MOUNT_TYPES


# ======================================================================================
# Real bugs on origin/main (strict xfail)
# ======================================================================================


@pytest.mark.xfail(
    strict=True,
    reason="cloud_folders follows a symlink at Users/ and lists cloud folders outside the "
    "Windows disk, although scan.py says it never follows symbolic links",
)
def test_users_symlink_to_outside_is_not_followed(work):
    outside = work / "outside"
    (outside / "Bob" / "OneDrive").mkdir(parents=True)
    (outside / "Bob" / "OneDrive" / "secret.txt").write_bytes(b"x")
    volume = work / "win"
    volume.mkdir()
    os.symlink(outside, volume / "Users")
    assert scan.cloud_folders(volume, attributes=lambda _p: None) == []


CONTROL_OR_BIDI = (
    set(range(0x20))
    | set(range(0x7F, 0xA0))
    | {0x061C, 0x200E, 0x200F, *range(0x202A, 0x202F), *range(0x2066, 0x206A)}
)


def has_unsafe(text: str) -> bool:
    # Line breaks that the command itself prints are fine; names never contain them.
    return any(ord(ch) in CONTROL_OR_BIDI for ch in text.replace("\n", ""))


HOSTILE_FOLDER = "OneDrive\x1b[31m\u202e"
HOSTILE_FILE = "bad\x1b]0;x\x07\nname\u202e.txt"


@pytest.mark.xfail(
    strict=True,
    reason="terminal output prints folder names and example file names with ESC, BEL, "
    "newline and BiDi characters unchanged",
)
def test_terminal_output_escapes_control_and_bidi_characters(work, monkeypatch):
    volume = work / "win"
    folder = volume / "Users" / "Tester" / HOSTILE_FOLDER
    folder.mkdir(parents=True)
    (folder / HOSTILE_FILE).write_bytes(b"x")
    use_attributes(
        monkeypatch, fake_attributes({HOSTILE_FOLDER: CLOUD_FOLDER, HOSTILE_FILE: CLOUD_FILE})
    )
    rc, out, _ = run_cli(["check", str(volume)])
    assert rc == 0
    assert "Some files" in out
    assert not has_unsafe(out)


@pytest.mark.xfail(
    strict=True,
    reason="JSON output (ensure_ascii=False) leaves BiDi override characters raw in folder "
    "and example names",
)
def test_json_output_escapes_bidi_characters(work, monkeypatch):
    volume = work / "win"
    folder = volume / "Users" / "Tester" / "OneDrive\u202e"
    folder.mkdir(parents=True)
    use_attributes(monkeypatch, fake_attributes({"OneDrive\u202e": CLOUD_FOLDER}))
    rc, out, _ = run_cli(["check", "--json", str(volume)])
    assert rc == 0
    assert "OneDrive" in out
    assert "\u202e" not in out


@pytest.mark.xfail(
    strict=True,
    reason="a volume root without read/search permission raises an uncaught PermissionError "
    "traceback instead of exit code 2",
)
def test_unreadable_volume_root_fails_cleanly(work):
    volume = make_volume(work / "win")
    volume.chmod(0)
    try:
        rc, _, err = run_cli(["check", str(volume)])
    finally:
        volume.chmod(0o755)
    assert rc == 2
    assert "Traceback" not in err


@pytest.mark.xfail(
    strict=True,
    reason="an unreadable Users/ is reported as 'No cloud folders found.' with exit code 0, "
    "which is not honest",
)
def test_unreadable_users_is_not_reported_as_no_cloud_folders(work):
    volume = make_volume(work / "win")
    (volume / "Users").chmod(0)
    try:
        rc, out, _ = run_cli(["check", str(volume)])
    finally:
        (volume / "Users").chmod(0o755)
    assert not (rc == 0 and "No cloud folders found." in out)


@pytest.mark.xfail(
    strict=True,
    reason="an unreadable cloud folder is reported as 'all 0 files are on the disk', which "
    "is not honest",
)
def test_unreadable_cloud_folder_is_not_reported_as_all_files_here(work):
    volume = make_volume(work / "win")
    folder = volume / "Users" / "Tester" / "OneDrive"
    folder.chmod(0)
    try:
        rc, out, _ = run_cli(["check", str(volume)])
    finally:
        folder.chmod(0o755)
    assert "all 0 files are on the disk" not in out
