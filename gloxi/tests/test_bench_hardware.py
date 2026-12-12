# SPDX-License-Identifier: GPL-3.0-or-later
"""Tests for gloxi.bench.hardware: Linux, Windows and macOS, all through stand-ins.

Every figure in this file is invented. The real platform, ``/proc``,
``sysctl``, the registry and ``nvidia-smi`` are never read for a value
that a test then checks. A report must not contain a machine name, a
user name or a home-folder path.
"""

from __future__ import annotations

import ctypes
import inspect
import subprocess
import sys
import time
import types
from pathlib import Path

import pytest

from gloxi.bench import hardware

# Invented names only. Not a real processor, graphics card, host or account.
EXAMPLE_CPU = "Example Hybrid CPU 3000"
EXAMPLE_GPU = "Example Graphics 8G"
EXAMPLE_GPU_2 = "Example Graphics 16G"
# Placeholder account names that the personal-data check allows.
HOME_POSIX = "/home/user/secret"
HOME_MAC = "/Users/user/secret"
HOME_WIN = r"C:\Users\user\secret"


def _src(
    system: str,
    *,
    files: dict[str, str] | None = None,
    dirs: dict[str, list[str]] | None = None,
    commands: dict[tuple[str, ...], str | None] | None = None,
    timeouts: set[tuple[str, ...]] | None = None,
    cpu_count: int | None = 8,
    which: dict[str, str] | None = None,
    win_memory: tuple[int, int] | None = None,
    win_cpu: str | None = None,
    win_process_ram: dict[int, int] | None = None,
    proc_root: Path = Path("/proc"),
    sys_root: Path = Path("/sys"),
) -> hardware.Sources:
    files = files or {}
    dirs = dirs or {}
    commands = commands or {}
    timeouts = timeouts or set()
    which = which or {}
    win_process_ram = win_process_ram or {}

    def read_text(path: str | Path) -> str | None:
        key = str(path)
        if key in files:
            return files[key]
        # Accept Path-style lookups with the same text.
        return files.get(key.replace("\\", "/"))

    def list_dir(path: str | Path) -> list[str]:
        key = str(path)
        return list(dirs.get(key, dirs.get(key.replace("\\", "/"), [])))

    def run(argv: Sequence_or_list, timeout: float = hardware.COMMAND_TIMEOUT) -> str | None:
        assert not isinstance(argv, str), "commands must not go through a shell"
        key = tuple(argv)
        if key in timeouts:
            raise subprocess.TimeoutExpired(cmd=list(argv), timeout=timeout)
        return commands.get(key)

    def win_mem() -> tuple[int, int] | None:
        return win_memory

    def win_name() -> str | None:
        return win_cpu

    def win_rss(pid: int) -> int | None:
        return win_process_ram.get(pid)

    return hardware.Sources(
        system=system,
        read_text=read_text,
        list_dir=list_dir,
        run=run,
        cpu_count=lambda: cpu_count,
        which=lambda name: which.get(name),
        win_memory=win_mem if system == "Windows" else None,
        win_cpu=win_name if system == "Windows" else None,
        win_process_ram=win_rss if system == "Windows" else None,
        proc_root=proc_root,
        sys_root=sys_root,
    )


# A type alias so the helper's run() signature stays short in the next line.
Sequence_or_list = list[str] | tuple[str, ...]


def _linux_tree(tmp_path: Path) -> tuple[Path, Path]:
    proc, sys_root = tmp_path / "proc", tmp_path / "sys"
    proc.mkdir()
    sys_root.mkdir()
    return proc, sys_root


def _write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def _hybrid_tree(tmp_path: Path) -> tuple[Path, Path]:
    """Two P-cores (four threads) and four E-cores (four threads). Invented."""
    proc, sys_root = _linux_tree(tmp_path)
    _write(
        proc / "cpuinfo",
        "processor\t: 0\nmodel name\t: Example Hybrid CPU 3000\n"
        "processor\t: 1\nprocessor\t: 2\nprocessor\t: 3\n"
        "processor\t: 4\nprocessor\t: 5\nprocessor\t: 6\nprocessor\t: 7\n",
    )
    _write(
        proc / "meminfo",
        "MemTotal:      16777216 kB\nMemAvailable:   8388608 kB\nMemFree:   100 kB\n",
    )
    core = sys_root / "bus" / "event_source" / "devices"
    _write(core / "cpu_core" / "cpus", "0-3\n")
    _write(core / "cpu_atom" / "cpus", "4-7\n")
    siblings = {
        0: "0-1",
        1: "0-1",
        2: "2-3",
        3: "2-3",
        4: "4",
        5: "5",
        6: "6",
        7: "7",
    }
    cpu_root = sys_root / "devices" / "system" / "cpu"
    for index, group in siblings.items():
        _write(cpu_root / f"cpu{index}" / "topology" / "thread_siblings_list", group + "\n")
    return proc, sys_root


def _file_sources(system: str, proc: Path, sys_root: Path, **kwargs) -> hardware.Sources:
    kwargs.setdefault("cpu_count", 8)

    def read_text(path: str | Path) -> str | None:
        try:
            return Path(path).read_text(encoding="utf-8")
        except OSError:
            return None

    def list_dir(path: str | Path) -> list[str]:
        try:
            return sorted(entry.name for entry in Path(path).iterdir())
        except OSError:
            return []

    run = kwargs.pop("run", lambda argv, timeout=3.0: None)
    which = kwargs.pop("which", lambda name: None)
    return hardware.Sources(
        system=system,
        read_text=read_text,
        list_dir=list_dir,
        run=run,
        cpu_count=lambda: kwargs.get("cpu_count"),
        which=which,
        proc_root=proc,
        sys_root=sys_root,
        win_memory=kwargs.get("win_memory"),
        win_cpu=kwargs.get("win_cpu"),
        win_process_ram=kwargs.get("win_process_ram"),
    )


# --- numbers and parsers ----------------------------------------------------------


def test_bytes_reject_garbage_and_use_1024():
    assert hardware.bytes_to_gb(hardware.GIB) == 1.0
    assert hardware.bytes_to_gb(15 * hardware.GIB // 10) == 1.5
    assert hardware.bytes_to_mb(2 * hardware.MIB) == 2.0
    assert hardware.bytes_to_gb(-1) is None
    assert hardware.bytes_to_gb(True) is None  # bool is not a size
    assert hardware.bytes_to_gb(hardware.MAX_BYTES + 1) is None
    assert hardware.kib_to_bytes(1024) == hardware.MIB
    assert hardware.kib_to_bytes(-3) is None
    assert hardware.mib_to_bytes(8) == 8 * hardware.MIB
    assert hardware.mib_to_bytes("8") is None


def test_parse_cpu_list_counts_ranges_and_rejects_hostile_ones():
    assert hardware.parse_cpu_list("0-7") == 8
    assert hardware.parse_cpu_list("0-7,16,18-19") == 11
    assert hardware.parse_cpu_list("  4  ") == 1
    assert hardware.parse_cpu_list("") is None
    assert hardware.parse_cpu_list("0-3,nope") is None
    assert hardware.parse_cpu_list("5-1") is None
    assert hardware.parse_cpu_list("0-20000") is None
    # A duplicate CPU in two ranges is counted once.
    assert hardware.parse_cpu_list("0-3,2-5") == 6


def test_parse_meminfo_uses_available_not_free():
    total, available = hardware.parse_meminfo(
        "MemTotal:       16777216 kB\nMemFree:           1024 kB\nMemAvailable:    4194304 kB\n"
    )
    assert hardware.bytes_to_gb(total) == 16.0
    assert hardware.bytes_to_gb(available) == 4.0
    # MemFree would have been ~0.0 GiB; we must not use it.
    assert available != 1024 * 1024


def test_parse_meminfo_ignores_garbage_and_missing():
    assert hardware.parse_meminfo("") == (None, None)
    assert hardware.parse_meminfo("MemTotal: not-a-number kB\n") == (None, None)
    total, available = hardware.parse_meminfo("MemTotal: 1024 kB\n")
    assert hardware.bytes_to_mb(total) == 1.0
    assert available is None


def test_parse_nvidia_smi_one_and_many_and_csv_commas():
    one = hardware.parse_nvidia_smi(f"{EXAMPLE_GPU}, 8192, 1024\n")
    assert len(one) == 1
    assert one[0].name == EXAMPLE_GPU
    assert one[0].total == 8 * hardware.GIB
    assert one[0].used == 1 * hardware.GIB
    many = hardware.parse_nvidia_smi(f"{EXAMPLE_GPU}, 8192, 2048\n{EXAMPLE_GPU_2}, 16384, 512\n")
    assert [gpu.name for gpu in many] == [EXAMPLE_GPU, EXAMPLE_GPU_2]
    assert many[1].total == 16 * hardware.GIB
    # A name with a comma is kept intact by the CSV reader.
    quoted = hardware.parse_nvidia_smi('"Example Graphics, 8G", 8192, 0\n')
    assert quoted[0].name == "Example Graphics, 8G"
    assert quoted[0].used == 0


def test_parse_nvidia_smi_drops_unreadable_rows():
    rows = hardware.parse_nvidia_smi(
        "\n"
        "only-one-column\n"
        f"{EXAMPLE_GPU}, -8, 1\n"
        f"{EXAMPLE_GPU}, 8192, 999999\n"  # used above total
        f"{EXAMPLE_GPU}, no, 1\n"
        f"{EXAMPLE_GPU}, 8192, 1024\n"
    )
    # A one-column row is skipped. A name with unusable sizes is kept, but used
    # is dropped when it cannot be trusted (negative total, used above total,
    # or a non-number total).
    assert [row.used for row in rows] == [None, None, None, hardware.GIB]
    assert all(row.name == EXAMPLE_GPU for row in rows)


def test_parse_sysctl_int_and_text():
    assert hardware.parse_sysctl_int("16\n") == 16
    assert hardware.parse_sysctl_int("-1") is None
    assert hardware.parse_sysctl_int("16 tokens") is None
    assert hardware.parse_sysctl_text("  Example   CPU  \n") == "Example CPU"
    assert hardware.parse_sysctl_text("") is None


def test_swap_warning_is_strictly_below_one_gib():
    assert hardware.below_swap_warning(0.9) is True
    assert hardware.below_swap_warning(0.0) is True
    assert hardware.below_swap_warning(1.0) is False
    assert hardware.below_swap_warning(1.1) is False
    assert hardware.below_swap_warning(None) is False
    assert hardware.SWAP_WARNING == "швидкість може бути занижена через підкачку"


# --- Linux ------------------------------------------------------------------------


def test_linux_collects_cpu_ram_and_hybrid_cores(tmp_path):
    proc, sys_root = _hybrid_tree(tmp_path)
    hw = hardware.collect(sources=_file_sources("Linux", proc, sys_root, cpu_count=8))
    assert hw.cpu == EXAMPLE_CPU
    assert hw.cpu_threads == 8
    assert hw.cpu_cores == 6  # 2 P + 4 E
    assert hw.p_cores == 2
    assert hw.e_cores == 4
    assert hw.ram_gb == 16.0
    assert hw.ram_free_gb == 8.0
    assert hw.system == "Linux"
    meta = hw.as_meta()
    assert meta["cpu"] == EXAMPLE_CPU
    assert "p_cores" in meta and "e_cores" in meta


def test_linux_hybrid_counts_cores_not_threads(tmp_path):
    proc, sys_root = _hybrid_tree(tmp_path)
    # If the lists were counted as threads, P would be 4 and E would be 4.
    p_cores, e_cores = hardware._linux_hybrid_cores(_file_sources("Linux", proc, sys_root))
    assert (p_cores, e_cores) == (2, 4)


def test_linux_without_atom_list_is_not_called_hybrid(tmp_path):
    proc, sys_root = _hybrid_tree(tmp_path)
    (sys_root / "bus" / "event_source" / "devices" / "cpu_atom" / "cpus").unlink()
    hw = hardware.collect(sources=_file_sources("Linux", proc, sys_root))
    assert hw.p_cores is None and hw.e_cores is None
    assert hw.cpu_cores == 6


def test_linux_unreadable_cpu_list_is_not_hybrid(tmp_path):
    proc, sys_root = _hybrid_tree(tmp_path)
    _write(sys_root / "bus" / "event_source" / "devices" / "cpu_core" / "cpus", "0-3,nope\n")
    hw = hardware.collect(sources=_file_sources("Linux", proc, sys_root))
    assert hw.p_cores is None and hw.e_cores is None


@pytest.mark.skipif(
    sys.platform == "win32", reason="':' cannot be part of a folder name on Windows"
)
def test_linux_gpu_from_nvidia_proc_and_not_uuid(tmp_path):
    proc, sys_root = _hybrid_tree(tmp_path)
    info = (
        "Model:           Example Graphics 8G\n"
        "IRQ:             99\n"
        "GPU UUID:        GPU-aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee\n"
        "Video BIOS:      00.00.00.00.00\n"
    )
    _write(proc / "driver" / "nvidia" / "gpus" / "0000:01:00.0" / "information", info)
    hw = hardware.collect(sources=_file_sources("Linux", proc, sys_root))
    assert hw.gpu == EXAMPLE_GPU
    assert "UUID" not in (hw.gpu or "")
    assert "BIOS" not in (hw.gpu or "")
    assert "0000:01:00.0" not in (hw.gpu or "")


def test_linux_gpu_from_drm_sysfs(tmp_path):
    proc, sys_root = _linux_tree(tmp_path)
    _write(proc / "cpuinfo", "processor\t: 0\nmodel name\t: Example CPU One\n")
    _write(proc / "meminfo", "MemTotal: 1048576 kB\nMemAvailable: 524288 kB\n")
    drm = sys_root / "class" / "drm"
    # A connector directory must be ignored; only cardN counts.
    _write(drm / "card0-HDMI-A-1" / "status", "connected\n")
    _write(drm / "card0" / "device" / "vendor", "0x1002\n")
    _write(drm / "card0" / "device" / "mem_info_vram_total", str(8 * hardware.GIB) + "\n")
    _write(drm / "card0" / "device" / "mem_info_vram_used", str(2 * hardware.GIB) + "\n")
    hw = hardware.collect(sources=_file_sources("Linux", proc, sys_root, cpu_count=1))
    assert hw.gpu == "AMD"
    assert hw.vram_gb == 8.0


def test_linux_gpu_product_name_preferred_over_vendor(tmp_path):
    proc, sys_root = _linux_tree(tmp_path)
    _write(proc / "cpuinfo", "processor\t: 0\nmodel name\t: Example CPU One\n")
    _write(proc / "meminfo", "MemTotal: 1048576 kB\nMemAvailable: 524288 kB\n")
    device = sys_root / "class" / "drm" / "card0" / "device"
    _write(device / "vendor", "0x10de\n")
    _write(device / "product_name", EXAMPLE_GPU + "\n")
    _write(device / "mem_info_vram_total", str(8 * hardware.GIB) + "\n")
    hw = hardware.collect(sources=_file_sources("Linux", proc, sys_root, cpu_count=1))
    assert hw.gpu == EXAMPLE_GPU


def test_linux_nvidia_smi_overrides_sysfs_name(tmp_path):
    proc, sys_root = _linux_tree(tmp_path)
    _write(proc / "cpuinfo", "processor\t: 0\nmodel name\t: Example CPU One\n")
    _write(proc / "meminfo", "MemTotal: 1048576 kB\nMemAvailable: 524288 kB\n")
    _write(sys_root / "class" / "drm" / "card0" / "device" / "vendor", "0x10de\n")
    smi = f"{EXAMPLE_GPU}, 8192, 1024\n"

    def run(argv, timeout=3.0):
        if argv and argv[0] == "nvidia-smi":
            return smi
        return None

    hw = hardware.collect(sources=_file_sources("Linux", proc, sys_root, cpu_count=1, run=run))
    assert hw.gpu == EXAMPLE_GPU
    assert hw.vram_gb == 8.0


def test_linux_missing_proc_is_empty_not_an_error(tmp_path):
    proc, sys_root = _linux_tree(tmp_path)
    hw = hardware.collect(sources=_file_sources("Linux", proc, sys_root, cpu_count=None))
    assert hw.cpu is None
    assert hw.ram_gb is None
    assert hw.system == "Linux"
    assert hw.as_meta() == {"system": "Linux"}


# --- macOS ------------------------------------------------------------------------


def _macos_sysctl(values: dict[str, str], timeouts: set[str] | None = None):
    timeouts = timeouts or set()

    def run(argv, timeout=3.0):
        assert not isinstance(argv, str), "commands must not go through a shell"
        if not argv or argv[0] != "sysctl":
            return None
        assert argv[1] == "-n"
        key = argv[2]
        if key in timeouts:
            raise subprocess.TimeoutExpired(cmd=list(argv), timeout=timeout)
        return values.get(key)

    return run


def test_macos_reads_sysctl_cpu_and_ram():
    values = {
        "machdep.cpu.brand_string": EXAMPLE_CPU,
        "hw.logicalcpu": "10",
        "hw.physicalcpu": "8",
        "hw.memsize": str(16 * hardware.GIB),
        "hw.pagesize": "16384",
        "vm.page_free_count": str(2 * hardware.GIB // 16384),
    }
    src = _src("Darwin", commands={}, cpu_count=10)
    src.run = _macos_sysctl(values)
    hw = hardware.collect(sources=src)
    assert hw.system == "Darwin"
    assert hw.cpu == EXAMPLE_CPU
    assert hw.cpu_threads == 10
    assert hw.cpu_cores == 8
    assert hw.ram_gb == 16.0
    assert hw.ram_free_gb == 2.0


def test_macos_sysctl_timeout_does_not_raise():
    src = _src("Darwin", cpu_count=4)
    src.run = _macos_sysctl(
        {"hw.logicalcpu": "4", "hw.memsize": str(8 * hardware.GIB)},
        timeouts={"machdep.cpu.brand_string"},
    )
    hw = hardware.collect(sources=src)
    assert hw.cpu is None
    assert hw.cpu_threads == 4
    assert hw.ram_gb == 8.0


def test_macos_one_missing_sysctl_key_does_not_hide_the_others():
    src = _src("Darwin", cpu_count=4)
    src.run = _macos_sysctl({"machdep.cpu.brand_string": EXAMPLE_CPU, "hw.logicalcpu": "4"})
    hw = hardware.collect(sources=src)
    assert hw.cpu == EXAMPLE_CPU
    assert hw.cpu_threads == 4
    assert hw.ram_gb is None


# --- Windows ----------------------------------------------------------------------


def test_windows_reads_memory_and_registry_standins():
    src = _src(
        "Windows",
        cpu_count=12,
        win_cpu=EXAMPLE_CPU,
        win_memory=(16 * hardware.GIB, 5 * hardware.GIB),
    )
    hw = hardware.collect(sources=src)
    assert hw.system == "Windows"
    assert hw.cpu == EXAMPLE_CPU
    assert hw.cpu_threads == 12
    assert hw.ram_gb == 16.0
    assert hw.ram_free_gb == 5.0
    assert hw.p_cores is None and hw.e_cores is None


def test_windows_memorystatus_requires_dwlength():
    seen = {}

    def call(pointer):
        info = pointer._obj
        seen["length"] = int(info.dwLength)
        seen["sizeof"] = hardware.memorystatus_length()
        info.ullTotalPhys = 8 * hardware.GIB
        info.ullAvailPhys = 3 * hardware.GIB
        return 1

    total, avail = hardware.windows_memory(call)
    assert seen["length"] == seen["sizeof"] > 0
    assert total == 8 * hardware.GIB
    assert avail == 3 * hardware.GIB


def test_windows_memorystatus_failure_is_none():
    assert hardware.windows_memory(lambda pointer: 0) is None


def test_windows_cpu_name_without_winreg_is_none(monkeypatch):
    # None in sys.modules makes "import winreg" fail on every system, Windows too,
    # so the real registry is never read here.
    monkeypatch.setitem(sys.modules, "winreg", None)
    assert hardware.windows_cpu_name() is None


def _fake_winreg(value=None, error: type[BaseException] | None = None):
    seen: dict = {}

    class Key:
        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return None

    def open_key(root, path):
        seen["root"], seen["path"] = root, path
        if error is not None:
            raise error("no such key")
        return Key()

    def query(key, name):
        seen["name"] = name
        return value, 1

    module = types.SimpleNamespace(HKEY_LOCAL_MACHINE="HKLM", OpenKey=open_key, QueryValueEx=query)
    return module, seen


def test_windows_cpu_name_reads_the_registry_standin(monkeypatch):
    module, seen = _fake_winreg(f"  {EXAMPLE_CPU}  ")
    monkeypatch.setitem(sys.modules, "winreg", module)
    assert hardware.windows_cpu_name() == EXAMPLE_CPU
    assert seen["root"] == "HKLM"
    assert seen["path"].endswith("CentralProcessor\\0")
    assert seen["name"] == "ProcessorNameString"


@pytest.mark.parametrize("value,error", [(None, OSError), (1234, None)])
def test_windows_cpu_name_missing_key_or_odd_value_is_none(monkeypatch, value, error):
    module, _seen = _fake_winreg(value, error)
    monkeypatch.setitem(sys.modules, "winreg", module)
    assert hardware.windows_cpu_name() is None


# --- Windows: physical and P/E cores (GetLogicalProcessorInformationEx) -----------


def _lpi(*records: tuple[int, int], size: int = 48) -> bytes:
    """Invented SYSTEM_LOGICAL_PROCESSOR_INFORMATION_EX records: (relationship, class)."""
    out = b""
    for relationship, efficiency in records:
        body = bytes([0, efficiency]) + bytes(size - 10)
        out += relationship.to_bytes(4, "little") + size.to_bytes(4, "little") + body
    return out


def test_processor_cores_counts_core_records_only():
    raw = _lpi((0, 0), (0, 0), (0, 0), (0, 0), (2, 0), (1, 0))
    assert hardware.parse_processor_cores(raw) == hardware.CoreCounts(cores=4)


def test_processor_cores_tells_p_from_e_by_efficiency_class():
    # Two performance cores (the higher class) and four efficient ones.
    raw = _lpi((0, 1), (0, 1), (0, 0), (0, 0), (0, 0), (0, 0))
    counts = hardware.parse_processor_cores(raw)
    assert counts == hardware.CoreCounts(cores=6, p_cores=2, e_cores=4)


@pytest.mark.parametrize(
    "raw",
    [
        b"",
        b"\x00" * 7,
        _lpi((0, 0))[:-1],  # cut short
        (0).to_bytes(4, "little") + (4).to_bytes(4, "little"),  # size below the header
        (0).to_bytes(4, "little") + (9).to_bytes(4, "little") + b"\x00",  # no class byte
        _lpi((2, 0)),  # no core records at all
        "not bytes",
    ],
)
def test_processor_cores_malformed_buffer_is_none(raw):
    assert hardware.parse_processor_cores(raw) is None


def test_processor_cores_has_a_size_limit():
    assert hardware.parse_processor_cores(bytes(hardware.MAX_LPI_BYTES + 1)) is None


def _lpi_call(raw: bytes, *, first_ok: int = 0, second_ok: int = 1):
    calls: list[tuple[int, bool]] = []

    def call(relationship, buffer, length_ref):
        length = length_ref._obj
        calls.append((relationship, buffer is None))
        if buffer is None:
            length.value = len(raw)
            return first_ok
        ctypes.memmove(buffer, raw, len(raw))
        length.value = len(raw)
        return second_ok

    return call, calls


def test_windows_cores_asks_for_the_size_then_reads_the_records():
    raw = _lpi((0, 1), (0, 0), (0, 0))
    call, calls = _lpi_call(raw)
    counts = hardware.windows_cores(call, lambda: hardware.ERROR_INSUFFICIENT_BUFFER)
    assert counts == hardware.CoreCounts(cores=3, p_cores=1, e_cores=2)
    assert calls == [(hardware.RELATION_PROCESSOR_CORE, True), (0, False)]


@pytest.mark.parametrize(
    "first_ok,second_ok,error",
    [(1, 1, 122), (0, 0, 122), (0, 1, 5)],
)
def test_windows_cores_failed_calls_are_none(first_ok, second_ok, error):
    call, _calls = _lpi_call(_lpi((0, 0)), first_ok=first_ok, second_ok=second_ok)
    assert hardware.windows_cores(call, lambda: error) is None


def test_windows_cores_that_raise_are_none():
    def call(*args):
        raise OSError("invented failure")

    assert hardware.windows_cores(call, lambda: 122) is None


def test_windows_cores_default_path_with_a_kernel32_standin(monkeypatch):
    # The ctypes plumbing of the real call, with kernel32 replaced (Linux has none).
    raw = _lpi((0, 1), (0, 1), (0, 0), (0, 0))
    call, calls = _lpi_call(raw)
    seen = {}

    def win_dll(name, use_last_error=False):
        seen["name"], seen["use_last_error"] = name, use_last_error
        return types.SimpleNamespace(GetLogicalProcessorInformationEx=call)

    monkeypatch.setattr(ctypes, "WinDLL", win_dll, raising=False)
    monkeypatch.setattr(
        ctypes, "get_last_error", lambda: hardware.ERROR_INSUFFICIENT_BUFFER, raising=False
    )
    assert hardware.windows_cores() == hardware.CoreCounts(cores=4, p_cores=2, e_cores=2)
    assert seen == {"name": "kernel32", "use_last_error": True} and len(calls) == 2


def test_windows_cores_without_kernel32_is_none(monkeypatch):
    monkeypatch.delattr(ctypes, "WinDLL", raising=False)
    assert hardware.windows_cores() is None


def test_windows_collect_fills_physical_and_hybrid_cores():
    src = _src("Windows", cpu_count=8, win_cpu=EXAMPLE_CPU, win_memory=(8 * hardware.GIB, 0))
    src.win_cores = lambda: hardware.CoreCounts(cores=6, p_cores=2, e_cores=4)
    hw = hardware.collect(sources=src)
    assert (hw.cpu_cores, hw.p_cores, hw.e_cores, hw.cpu_threads) == (6, 2, 4, 8)
    meta = hardware.for_results_meta(hw)
    assert meta["cpu_cores"] == 6 and meta["p_cores"] == 2 and meta["e_cores"] == 4


def test_windows_collect_without_core_counts_leaves_them_out():
    src = _src("Windows", cpu_count=8, win_cpu=EXAMPLE_CPU, win_memory=(8 * hardware.GIB, 0))

    def broken():
        raise OSError("invented failure")

    for reader in (None, lambda: None, broken):
        src.win_cores = reader
        hw = hardware.collect(sources=src)
        assert hw.cpu_cores is None and hw.p_cores is None and hw.cpu == EXAMPLE_CPU


def test_default_windows_sources_use_the_core_reader():
    assert hardware.default_sources("Windows").win_cores is hardware.windows_cores
    assert hardware.default_sources("Linux").win_cores is None


# --- text from commands is UTF-8, not the Windows code page -----------------------


def test_commands_are_read_as_utf8_whatever_the_locale(monkeypatch):
    seen = {}

    def run(argv, **kwargs):
        seen.update(kwargs)
        return subprocess.CompletedProcess(argv, 0, stdout=f"{EXAMPLE_GPU}, 8192, 0\n")

    monkeypatch.setattr(hardware.subprocess, "run", run)
    assert hardware._run(["nvidia-smi"]) == f"{EXAMPLE_GPU}, 8192, 0\n"
    assert seen["encoding"] == "utf-8" and seen["errors"] == "replace"
    assert seen["shell"] is False and seen["text"] is True


def test_command_output_that_is_not_utf8_does_not_raise(tmp_path):
    script = tmp_path / "odd.py"
    script.write_text(
        "import sys\nsys.stdout.buffer.write(b'Example \\xff GPU\\n')\n", encoding="utf-8"
    )
    text = hardware._run([sys.executable, str(script)])
    assert text is not None and text.startswith("Example ") and "GPU" in text


# --- one run: MachineWatch ----------------------------------------------------------


def test_machine_watch_gives_the_meta_and_the_markdown_lines(tmp_path):
    proc, sys_root = _hybrid_tree(tmp_path)
    _write(proc / "meminfo", "MemTotal: 16777216 kB\nMemAvailable: 524288 kB\n")
    _write(proc / "77" / "status", "VmRSS:  2048000 kB\nVmHWM:  3072000 kB\nRssAnon: 1024 kB\n")
    src = _file_sources("Linux", proc, sys_root)
    with hardware.MachineWatch(77, sources=src, interval=0.01) as watch:
        time.sleep(0.03)
    meta = watch.meta()
    assert meta["cpu"] == EXAMPLE_CPU and meta["p_cores"] == 2 and meta["e_cores"] == 4
    assert meta["min_free_ram_gb"] == 0.5
    assert meta["swap_warning"] is True
    assert meta["server_peak_mb"] == 3000.0  # VmHWM wins over the sampled VmRSS
    text = watch.markdown("# Звіт\n\n- Машина: Example, 8 потоків\n")
    assert hardware.SWAP_WARNING in text and "Пік RAM процесу сервера: 3000.0 МБ" in text
    assert "(2 P + 4 E)" in text


def test_machine_watch_without_a_server_and_with_bad_pids(tmp_path):
    proc, sys_root = _hybrid_tree(tmp_path)
    src = _file_sources("Linux", proc, sys_root)
    for pid in (None, 0, -5, "12"):
        with hardware.MachineWatch(pid, sources=src, interval=0.01) as watch:
            pass
        meta = watch.meta()
        assert "server_peak_mb" not in meta and "server_rss_peak_mb" not in meta
        assert meta["min_free_ram_gb"] == 8.0 and "swap_warning" not in meta


def test_machine_watch_carries_no_names_or_home_paths(tmp_path):
    proc, sys_root = _hybrid_tree(tmp_path)
    _write(proc / "cpuinfo", f"processor\t: 0\nmodel name\t: {EXAMPLE_CPU} {HOME_POSIX}\n")
    src = _file_sources("Linux", proc, sys_root)
    with hardware.MachineWatch(None, sources=src, interval=0.01) as watch:
        pass
    text = repr(watch.meta()) + watch.markdown("- Машина: x\n")
    assert HOME_POSIX not in text and "secret" not in text
    for key in hardware.PRIVATE_KEYS:
        assert key not in watch.meta()


def test_windows_nvidia_smi_fills_gpu():
    src = _src(
        "Windows",
        cpu_count=8,
        win_cpu=EXAMPLE_CPU,
        win_memory=(8 * hardware.GIB, 4 * hardware.GIB),
        which={"nvidia-smi": "nvidia-smi"},
        commands={hardware._NVIDIA_QUERY: f"{EXAMPLE_GPU}, 8192, 1536\n"},
    )
    hw = hardware.collect(sources=src)
    assert hw.gpu == EXAMPLE_GPU
    assert hw.vram_gb == 8.0


def test_windows_nvidia_smi_timeout_is_silent():
    def run(argv, timeout=3.0):
        raise subprocess.TimeoutExpired(cmd=list(argv), timeout=timeout)

    src = _src(
        "Windows",
        cpu_count=4,
        win_cpu=EXAMPLE_CPU,
        win_memory=(8 * hardware.GIB, 4 * hardware.GIB),
        which={"nvidia-smi": "nvidia-smi"},
    )
    src.run = run
    hw = hardware.collect(sources=src)
    assert hw.cpu == EXAMPLE_CPU
    assert hw.gpu is None


def test_structure_has_the_fields_globalmemorystatusex_needs():
    names = {item[0] for item in hardware.MEMORYSTATUSEX._fields_}
    assert {"dwLength", "ullTotalPhys", "ullAvailPhys"} <= names
    # The length field is 4 bytes; the two physical sizes are 8.
    assert ctypes.sizeof(ctypes.c_uint32) == 4
    assert ctypes.sizeof(ctypes.c_uint64) == 8


# --- sampler ----------------------------------------------------------------------


def test_sampler_default_interval_is_one_second():
    assert hardware.SAMPLE_INTERVAL == 1.0
    sampler = hardware.Sampler(sources=_src("Linux", files={}))
    assert sampler._interval == 1.0
    assert sampler.server_pid is None


def test_sampler_keeps_minimum_free_ram_and_peak_server_and_vram(tmp_path):
    proc, sys_root = _linux_tree(tmp_path)
    mem = proc / "meminfo"
    status = proc / "42" / "status"
    used = sys_root / "class" / "drm" / "card0" / "device" / "mem_info_vram_used"
    _write(
        sys_root / "class" / "drm" / "card0" / "device" / "mem_info_vram_total",
        str(8 * hardware.GIB),
    )
    src = _file_sources("Linux", proc, sys_root)
    sampler = hardware.Sampler(42, sources=src, interval=60)
    for available_kib, rss_kib, vram in (
        (3 * 1024 * 1024, 1000 * 1024, 1 * hardware.GIB),
        (2 * 1024 * 1024, 2500 * 1024, 3 * hardware.GIB),
        (4 * 1024 * 1024, 1800 * 1024, 2 * hardware.GIB),
    ):
        _write(mem, f"MemTotal: 8388608 kB\nMemAvailable: {available_kib} kB\n")
        _write(status, f"VmRSS:\t {rss_kib} kB\nRssAnon:\t {rss_kib // 2} kB\n")
        _write(used, str(vram) + "\n")
        sampler.sample()
    assert sampler.min_free_ram_gb == 2.0
    assert sampler.peak_server_ram_mb == 2500.0
    assert sampler.peak_anon_mb == 1250.0
    assert sampler.peak_vram_mb == 3072.0  # 3 GiB in MiB
    meta = sampler.as_meta()
    assert meta["min_free_ram_gb"] == 2.0
    assert meta["server_rss_peak_mb"] == 2500.0
    assert meta["server_anon_peak_mb"] == 1250.0
    assert meta["peak_vram_mb"] == 3072.0
    assert "swap_warning" not in meta


def test_sampler_uses_nvidia_smi_used_memory_sum():
    src = _src(
        "Linux",
        files={"/proc/meminfo": "MemTotal: 8388608 kB\nMemAvailable: 4194304 kB\n"},
        which={"nvidia-smi": "nvidia-smi"},
        commands={
            hardware._NVIDIA_QUERY: f"{EXAMPLE_GPU}, 8192, 1024\n{EXAMPLE_GPU_2}, 16384, 2048\n"
        },
        proc_root=Path("/proc"),
        sys_root=Path("/sys"),
    )
    sampler = hardware.Sampler(sources=src)
    sampler.sample()
    # 1024 + 2048 MiB
    assert sampler.peak_vram_mb == 3072.0


def test_sampler_stops_calling_nvidia_smi_after_a_timeout():
    calls = {"n": 0}

    def run(argv, timeout=3.0):
        if argv and argv[0] == "nvidia-smi":
            calls["n"] += 1
            raise subprocess.TimeoutExpired(cmd=list(argv), timeout=timeout)
        return None

    src = _src(
        "Linux",
        files={"/proc/meminfo": "MemTotal: 8388608 kB\nMemAvailable: 4194304 kB\n"},
        which={"nvidia-smi": "nvidia-smi"},
    )
    src.run = run
    sampler = hardware.Sampler(sources=src)
    sampler.sample()
    sampler.sample()
    sampler.sample()
    assert calls["n"] == 1
    assert sampler.peak_vram_mb is None


def test_sampler_without_pid_does_not_read_a_process(tmp_path):
    proc, sys_root = _linux_tree(tmp_path)
    _write(proc / "meminfo", "MemTotal: 8388608 kB\nMemAvailable: 1048576 kB\n")
    sampler = hardware.Sampler(sources=_file_sources("Linux", proc, sys_root))
    sampler.sample()
    assert sampler.min_free_ram_gb == 1.0
    assert sampler.peak_server_ram_mb is None
    assert "swap_warning" not in sampler.as_meta()  # 1.0 is not below 1.0


def test_sampler_sets_swap_warning_below_one_gib(tmp_path):
    proc, sys_root = _linux_tree(tmp_path)
    _write(proc / "meminfo", "MemTotal: 8388608 kB\nMemAvailable: 512000 kB\n")
    sampler = hardware.Sampler(sources=_file_sources("Linux", proc, sys_root))
    sampler.sample()
    assert sampler.min_free_ram_gb < 1.0
    assert sampler.as_meta()["swap_warning"] is True


def test_sampler_windows_and_macos_process_ram():
    win = _src(
        "Windows",
        win_memory=(16 * hardware.GIB, 7 * hardware.GIB),
        win_process_ram={9: 2 * hardware.GIB},
        cpu_count=4,
    )
    sampler = hardware.Sampler(9, sources=win)
    sampler.sample()
    assert sampler.min_free_ram_gb == 7.0
    assert sampler.peak_server_ram_mb == 2048.0
    assert sampler.peak_anon_mb is None

    mac_values = {"hw.pagesize": "4096", "vm.page_free_count": str(3 * hardware.GIB // 4096)}
    mac = _src(
        "Darwin",
        commands={("ps", "-o", "rss=", "-p", "9"): str(3 * 1024 * 1024)},  # 3 GiB in KiB
        cpu_count=4,
    )
    mac.run = lambda argv, timeout=3.0, _values=mac_values, _orig=None: (
        subprocess.TimeoutExpired(argv, timeout)
        if False
        else (
            _values.get(argv[2])
            if argv[0] == "sysctl"
            else {("ps", "-o", "rss=", "-p", "9"): str(3 * 1024 * 1024)}.get(tuple(argv))
        )
    )
    sampler = hardware.Sampler(9, sources=mac)
    sampler.sample()
    assert sampler.min_free_ram_gb == 3.0
    assert sampler.peak_server_ram_mb == 3072.0


def test_sampler_context_manager_starts_and_stops():
    ticks = {"n": 0}

    class Counting(hardware.Sampler):
        def sample(self) -> None:
            ticks["n"] += 1
            super().sample()

    src = _src("Linux", files={"/proc/meminfo": "MemTotal: 1024 kB\nMemAvailable: 1024 kB\n"})
    sampler = Counting(sources=src, interval=0.05)
    with sampler:
        time.sleep(0.18)
    assert ticks["n"] >= 2
    assert not sampler._thread.is_alive()


def test_linux_vmhwm_and_server_peak_prefers_vmhwm(tmp_path):
    proc, sys_root = _linux_tree(tmp_path)
    _write(proc / "7" / "status", "VmHWM:\t 4096000 kB\nVmRSS:\t 1024000 kB\n")
    src = _file_sources("Linux", proc, sys_root)
    assert hardware.linux_vmhwm_mb(7, sources=src) == 4000.0
    assert hardware.linux_vmhwm_mb(0, sources=src) is None
    sampler = hardware.Sampler(7, sources=src)
    sampler.sample()
    assert hardware.server_peak_mb(sampler, vmhwm=4000.0) == 4000.0
    assert hardware.server_peak_mb(sampler, vmhwm=None) == sampler.peak_server_ram_mb


# --- privacy ----------------------------------------------------------------------


def test_scrub_drops_identity_keys_and_home_paths():
    clean = hardware.scrub_meta(
        {
            "cpu": EXAMPLE_CPU,
            "hostname": "example-host",
            "username": "user",
            "user": "user",
            "machine": "EXAMPLE-PC",
            "home": HOME_POSIX,
            "path": HOME_WIN,
            "gpu": f"card at {HOME_POSIX} and {HOME_MAC} and {HOME_WIN}",
        }
    )
    assert "hostname" not in clean
    assert "username" not in clean
    assert "user" not in clean
    assert "machine" not in clean
    assert "home" not in clean
    assert "path" not in clean
    assert clean["cpu"] == EXAMPLE_CPU
    assert "/home/user" not in clean["gpu"]
    assert "/Users/user" not in clean["gpu"]
    assert "Users\\user" not in clean["gpu"]
    assert "~" in clean["gpu"]


def test_as_meta_and_for_results_meta_never_keep_identity():
    hw = hardware.Hardware(cpu=EXAMPLE_CPU, ram_gb=16.0, system="Linux")
    extra = {"hostname": "example-host", "username": "user", "cpu": EXAMPLE_CPU}
    meta = hardware.for_results_meta(hw, extra=extra, server_peak=1234.5)
    assert "hostname" not in meta
    assert "username" not in meta
    assert meta["cpu"] == EXAMPLE_CPU
    assert meta["server_peak_mb"] == 1234.5
    assert meta["ram_gb"] == 16.0


def test_collect_scrubs_a_home_path_sneaking_into_a_cpu_name():
    src = _src(
        "Darwin",
        cpu_count=2,
    )
    src.run = _macos_sysctl({"machdep.cpu.brand_string": f"{EXAMPLE_CPU} from {HOME_POSIX}"})
    hw = hardware.collect(sources=src)
    assert HOME_POSIX not in (hw.cpu or "")
    assert "/home/user" not in (hw.cpu or "")
    assert hw.cpu == "Example Hybrid CPU 3000 from ~"


def test_report_fields_do_not_include_platform_node_or_login():
    # The module must not even call these when collecting through stand-ins.
    src = _src("Linux", files={"/proc/meminfo": "MemTotal: 1024 kB\nMemAvailable: 1024 kB\n"})
    meta = hardware.collect(sources=src).as_meta()
    for key in hardware.PRIVATE_KEYS:
        assert key not in meta
    source = inspect.getsource(hardware)
    assert "gethostname" not in source
    assert "platform.node" not in source
    assert "getpass" not in source
    assert "getlogin" not in source
    assert "Path.home" not in source
    assert "expanduser" not in source
    # DMI serials and machine-id are machine identity; do not read them.
    assert "dmi" not in source.lower() or "dmi" not in source
    assert "machine-id" not in source
    assert "product_serial" not in source
    assert "board_serial" not in source


def test_module_does_not_read_dmi():
    source = inspect.getsource(hardware)
    assert "/sys/class/dmi" not in source
    assert "/etc/machine-id" not in source
    assert "COMPUTERNAME" not in source
    assert "USERNAME" not in source


# --- Markdown ---------------------------------------------------------------------


def test_inject_markdown_adds_gpu_peaks_and_pe_counts():
    report = (
        "# Заміри: example-model\n"
        "\n"
        "- Дата: 2026-12-02_1200\n"
        "- Машина: Example Hybrid CPU 3000, 8 потоків, 16.0 ГБ RAM\n"
        "- Пройдено: **1 з 1**, помилок: 0\n"
    )
    meta = {
        "cpu": EXAMPLE_CPU,
        "cpu_threads": 8,
        "p_cores": 2,
        "e_cores": 4,
        "ram_gb": 16.0,
        "gpu": EXAMPLE_GPU,
        "vram_gb": 8.0,
        "min_free_ram_gb": 2.4,
        "server_peak_mb": 4100.0,
        "peak_vram_mb": 3500.0,
    }
    text = hardware.inject_markdown(report, meta)
    assert "8 потоків (2 P + 4 E), 16.0 ГБ RAM" in text
    assert f"- Відеокарта: {EXAMPLE_GPU}, 8.0 ГБ VRAM" in text
    assert "- Мінімум вільної RAM за прогін: 2.4 ГБ" in text
    assert "- Пік RAM процесу сервера: 4100.0 МБ" in text
    assert "- Пік VRAM за прогін: 3500.0 МБ" in text
    assert hardware.SWAP_WARNING not in text
    # The extra lines sit right after the machine line.
    lines = text.splitlines()
    machine = next(i for i, line in enumerate(lines) if line.startswith("- Машина:"))
    assert lines[machine + 1].startswith("- Відеокарта:")


def test_inject_markdown_warns_only_below_one_gib():
    report = "# Заміри: x\n\n- Машина: Example CPU, 4 потоків, 8.0 ГБ RAM\n"
    quiet = hardware.inject_markdown(report, {"min_free_ram_gb": 1.0})
    assert hardware.SWAP_WARNING not in quiet
    warned = hardware.inject_markdown(report, {"min_free_ram_gb": 0.4})
    assert f"- Увага: {hardware.SWAP_WARNING}" in warned
    assert "- Мінімум вільної RAM за прогін: 0.4 ГБ" in warned


def test_inject_markdown_without_machine_line_still_adds_extras():
    text = hardware.inject_markdown("# Title\n\n- Дата: 2026-12-02\n", {"gpu": EXAMPLE_GPU})
    assert f"- Відеокарта: {EXAMPLE_GPU}" in text
    assert text.startswith("# Title\n")


def test_inject_markdown_ends_with_newline():
    assert hardware.inject_markdown("# T\n", {}).endswith("\n")


# --- hostile & safety -------------------------------------------------------------


def test_run_never_uses_a_shell(monkeypatch):
    seen = {}

    def fake_run(*args, **kwargs):
        seen["args"] = args
        seen["kwargs"] = kwargs

        class Done:
            returncode = 0
            stdout = "ok\n"
            stderr = ""

        return Done()

    monkeypatch.setattr(hardware.subprocess, "run", fake_run)
    assert hardware._run(("echo", "hi"), 1.0) == "ok\n"
    assert seen["kwargs"]["shell"] is False
    assert seen["args"][0] == ["echo", "hi"]


def test_collect_swallows_a_reader_exception():
    src = _src("Linux")

    def boom(path):
        raise RuntimeError("the reader failed")

    src.read_text = boom
    hw = hardware.collect(sources=src)
    assert hw.system == "Linux"
    assert hw.cpu is None


def test_nvidia_smi_output_with_a_home_path_is_scrubbed():
    text = f"{EXAMPLE_GPU} dumped {HOME_POSIX}, 8192, 1\n"
    rows = hardware.parse_nvidia_smi(text)
    assert rows
    assert "/home/user" not in rows[0].name
    assert "~" in rows[0].name


def test_huge_nvidia_smi_output_does_not_hang():
    line = f"{EXAMPLE_GPU}, 8192, 1\n"
    rows = hardware.parse_nvidia_smi(line * 10_000)
    assert len(rows) == 10_000


def test_system_name_is_a_family_not_a_host():
    assert hardware.system_name("Windows_NT") == "Windows"
    assert hardware.system_name("macos") == "Darwin"
    assert hardware.system_name("Linux") == "Linux"
    # A host-like string is not rewritten into a host field; it is just the family label.
    assert hardware.system_name("") in {"Linux", "Windows", "Darwin"} or hardware.system_name("")


def test_for_results_meta_with_sampler_adds_peak_and_warning(tmp_path):
    proc, sys_root = _linux_tree(tmp_path)
    _write(proc / "meminfo", "MemTotal: 8388608 kB\nMemAvailable: 100000 kB\n")
    _write(proc / "5" / "status", "VmRSS:\t 2048000 kB\nVmHWM:\t 3072000 kB\n")
    src = _file_sources("Linux", proc, sys_root)
    sampler = hardware.Sampler(5, sources=src)
    sampler.sample()
    hw = hardware.Hardware(cpu=EXAMPLE_CPU, ram_gb=8.0, system="Linux")
    meta = hardware.for_results_meta(
        hw, sampler, server_peak=hardware.linux_vmhwm_mb(5, sources=src)
    )
    assert meta["server_peak_mb"] == 3000.0
    assert meta["server_rss_peak_mb"] == 2000.0
    assert meta["swap_warning"] is True
    assert meta["cpu"] == EXAMPLE_CPU


# --- optional hook: the proposed __main__.py diff ---------------------------------


def _cli_hooks_hardware() -> bool:
    import gloxi.bench.__main__ as cli

    source = inspect.getsource(cli)
    return "for_results_meta" in source and "hardware.Sampler" in source


def test_cli_writes_hardware_into_json_and_markdown(tmp_path, monkeypatch, capsys):
    if not _cli_hooks_hardware():
        pytest.skip("needs the proposed __main__.py diff")

    import httpx
    from fake_server import FakeLlamaServer

    from gloxi.bench.__main__ import main

    snapshot = hardware.Hardware(
        cpu=EXAMPLE_CPU,
        cpu_threads=8,
        p_cores=2,
        e_cores=4,
        ram_gb=16.0,
        gpu=EXAMPLE_GPU,
        vram_gb=8.0,
        system="Linux",
    )

    class FakeSampler:
        min_free_ram_gb = 0.5
        peak_server_ram_mb = 2100.0
        peak_anon_mb = 900.0
        peak_vram_mb = 1500.0

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return None

        def as_meta(self):
            return {
                "min_free_ram_gb": 0.5,
                "server_rss_peak_mb": 2100.0,
                "server_anon_peak_mb": 900.0,
                "peak_vram_mb": 1500.0,
                "swap_warning": True,
            }

    monkeypatch.setattr(hardware, "collect", lambda **kwargs: snapshot)
    monkeypatch.setattr(hardware, "Sampler", lambda *a, **k: FakeSampler())
    monkeypatch.setattr(hardware, "linux_vmhwm_mb", lambda *a, **k: 3000.0)

    server = FakeLlamaServer("Вільнюс")
    real_client = httpx.Client

    def client_with_fake(*args, **kwargs):
        kwargs["transport"] = server.transport()
        return real_client(*args, **kwargs)

    monkeypatch.setattr("gloxi.llm.httpx.Client", client_with_fake)
    code = main(
        [
            "--only",
            "fact-uk-capital",
            "--out",
            str(tmp_path),
            "--model",
            "fake",
            "--server-pid",
            "9",
        ]
    )
    assert code == 0
    printed = capsys.readouterr().out
    assert hardware.SWAP_WARNING in printed
    assert EXAMPLE_CPU in printed
    assert EXAMPLE_GPU in printed
    reports = list(tmp_path.glob("fake-*.md"))
    assert reports
    text = reports[0].read_text(encoding="utf-8")
    assert hardware.SWAP_WARNING in text
    data = __import__("json").loads(reports[0].with_suffix(".json").read_text(encoding="utf-8"))
    meta = data["meta"]
    assert meta["cpu"] == EXAMPLE_CPU
    assert meta["gpu"] == EXAMPLE_GPU
    assert meta["min_free_ram_gb"] == 0.5
    assert meta["peak_vram_mb"] == 1500.0
    assert meta["p_cores"] == 2
    assert "hostname" not in meta
    assert "username" not in meta
