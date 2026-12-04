# SPDX-License-Identifier: GPL-3.0-or-later
"""Hardware and memory for a gloxi-bench report, on Linux, Windows and macOS (D105).

The existing ``machine_info`` in ``gloxi.bench`` only reads Linux ``/proc``,
so a report made on Windows has no processor, RAM or graphics, and a long
run never records how low free RAM fell or how high the model's VRAM went.

This module fills that gap. It reads:

- Linux: ``/proc`` and ``/sys`` (processor, P/E cores when the kernel
  exposes them, RAM, graphics).
- macOS: ``sysctl`` through ``subprocess`` with a timeout.
- Windows: ``GlobalMemoryStatusEx`` via ``ctypes``, the physical cores
  (and P/E cores on a hybrid processor) from
  ``GetLogicalProcessorInformationEx(RelationProcessorCore)`` via ``ctypes``,
  the processor name from the registry, and ``nvidia-smi`` with a timeout
  when it is present.

A background sampler, once a second, keeps the lowest free RAM, the peak
RAM of the model server process, and the peak VRAM. ``MachineWatch`` puts the
snapshot and the sampler together for one run: the fields for a results JSON
and the extra Markdown lines.

Nothing this module returns contains a machine name, a user name or a
home-folder path. It never reads DMI serials, host names or account
names. Python standard library only. It does not talk to a model or to
the network.
"""

from __future__ import annotations

import csv
import ctypes
import io
import os
import re
import subprocess
import threading
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

# A report warns when free RAM fell below this (GiB, written as "ГБ").
SWAP_WARN_GB = 1.0
SWAP_WARNING = "швидкість може бути занижена через підкачку"
SAMPLE_INTERVAL = 1.0
# sysctl and nvidia-smi must not stall a sample or a report.
COMMAND_TIMEOUT = 3.0

GIB = 1024**3
MIB = 1024**2
KIB = 1024
# Anything above this is not a plausible memory size.
MAX_BYTES = 10 * 1024**6  # 10 PiB

# Keys that must never appear in a report (a person or a machine).
PRIVATE_KEYS = frozenset(
    {
        "hostname",
        "username",
        "host",
        "user",
        "machine",
        "machine_name",
        "nodename",
        "computername",
        "login",
        "home",
        "homedir",
        "homepath",
        "path",
    }
)

# PCI vendor ids for a short graphics name when /sys has no product name.
_PCI_VENDOR = {
    0x10DE: "NVIDIA",
    0x1002: "AMD",
    0x8086: "Intel",
    0x13B5: "ARM",
    0x5143: "Qualcomm",
}

_HOME_RE = re.compile(
    r"(?i)(?:(?:/var)?/home/|/Users/|[A-Za-z]:[\\/]Users[\\/])"
    r"[^\s\\/]+(?:[\\/][^\s\\/]+)*"
)
_NVIDIA_QUERY = (
    "nvidia-smi",
    "--query-gpu=name,memory.total,memory.used",
    "--format=csv,noheader,nounits",
)
_CPU_LIST_PART = re.compile(r"^(\d+)(?:-(\d+))?$")
_MEMINFO_LINE = re.compile(r"^(\w+):\s+(\d+)\s*kB\s*$", re.I | re.M)
_SYSCTL_INT = re.compile(r"^-?\d+$")


# --- numbers ----------------------------------------------------------------------


def _finite_bytes(value: object) -> int | None:
    """A memory size in bytes, or None when it is not a plausible one."""
    if isinstance(value, bool) or not isinstance(value, int):
        return None
    return value if 0 <= value <= MAX_BYTES else None


def bytes_to_gb(value: object) -> float | None:
    raw = _finite_bytes(value)
    return None if raw is None else round(raw / GIB, 1)


def bytes_to_mb(value: object) -> float | None:
    raw = _finite_bytes(value)
    return None if raw is None else round(raw / MIB, 1)


def kib_to_bytes(value: object) -> int | None:
    if isinstance(value, bool) or not isinstance(value, int | float):
        return None
    if not 0 <= float(value) <= MAX_BYTES / KIB:
        return None
    return int(value) * KIB


def mib_to_bytes(value: object) -> int | None:
    if isinstance(value, bool) or not isinstance(value, int | float):
        return None
    if not 0 <= float(value) <= MAX_BYTES / MIB:
        return None
    return int(float(value) * MIB)


# --- privacy ----------------------------------------------------------------------


def scrub_text(text: str) -> str:
    """Replace a home-folder path in ``text`` so it cannot identify a person."""
    return _HOME_RE.sub("~", text)


def scrub_meta(meta: Mapping[str, Any]) -> dict[str, Any]:
    """Drop identity keys and strip home-folder paths from string values."""
    clean: dict[str, Any] = {}
    for key, value in meta.items():
        if key.lower() in PRIVATE_KEYS:
            continue
        if isinstance(value, str):
            value = scrub_text(value)
        clean[key] = value
    return clean


def below_swap_warning(min_free_ram_gb: float | None) -> bool:
    """True when free RAM fell below 1 GiB (not when it only reached 1 GiB)."""
    return min_free_ram_gb is not None and min_free_ram_gb < SWAP_WARN_GB


# --- parsing ----------------------------------------------------------------------


def parse_cpu_list(text: str) -> int | None:
    """Count logical CPUs in a sysfs list such as ``0-7,16,18-19``.

    A range of more than 10 000 CPUs, a backwards range, or any other
    unreadable token makes the whole list unusable (None), so a hostile
    file cannot inflate the count.
    """
    text = text.strip()
    if not text:
        return None
    seen: set[int] = set()
    for raw in text.split(","):
        part = raw.strip()
        if not part:
            continue
        match = _CPU_LIST_PART.fullmatch(part)
        if not match:
            return None
        start = int(match.group(1))
        end = int(match.group(2)) if match.group(2) is not None else start
        if end < start or end - start > 10_000:
            return None
        seen.update(range(start, end + 1))
    return len(seen) or None


def parse_meminfo(text: str) -> tuple[int | None, int | None]:
    """``MemTotal`` and ``MemAvailable`` from Linux ``/proc/meminfo``, in bytes.

    ``MemAvailable`` is the figure that matters for a model run: it includes
    cache the kernel can drop. ``MemFree`` is not used.
    """
    found: dict[str, int] = {}
    for match in _MEMINFO_LINE.finditer(text):
        key, raw = match.group(1), int(match.group(2))
        size = kib_to_bytes(raw)
        if size is not None:
            found[key] = size
    return found.get("MemTotal"), found.get("MemAvailable")


@dataclass(frozen=True)
class GpuReading:
    """One graphics device: a product name and memory in bytes (total, used)."""

    name: str
    total: int | None = None
    used: int | None = None


def parse_nvidia_smi(text: str) -> list[GpuReading]:
    """Rows of ``nvidia-smi --query-gpu=name,memory.total,memory.used`` (MiB)."""
    gpus: list[GpuReading] = []
    reader = csv.reader(io.StringIO(text))
    for row in reader:
        if len(row) < 3:
            continue
        name = scrub_text(" ".join(row[0].split()))
        if not name or name == "~":
            continue
        total = mib_to_bytes(_int_token(row[1]))
        used = mib_to_bytes(_int_token(row[2]))
        # A used value without a total, or a used value above the total, is dropped.
        if used is not None and (total is None or used > total):
            used = None
        gpus.append(GpuReading(name, total, used))
    return gpus


def _int_token(text: str) -> int | None:
    text = text.strip()
    if not text or not re.fullmatch(r"-?\d+(?:\.0+)?", text):
        return None
    try:
        return int(float(text))
    except ValueError:
        return None


def parse_sysctl_int(text: str) -> int | None:
    text = text.strip().splitlines()[0].strip() if text.strip() else ""
    if not _SYSCTL_INT.fullmatch(text):
        return None
    value = int(text)
    return value if 0 <= value <= 10**12 else None


def parse_sysctl_text(text: str) -> str | None:
    line = " ".join(text.split())
    return scrub_text(line) if line else None


# --- sources (so tests never have to read the real computer) ----------------------


def _read_text(path: str | Path) -> str | None:
    try:
        return Path(path).read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None


def _list_dir(path: str | Path) -> list[str]:
    try:
        return sorted(entry.name for entry in Path(path).iterdir())
    except OSError:
        return []


def _run(argv: Sequence[str], timeout: float = COMMAND_TIMEOUT) -> str | None:
    """Run ``argv`` with no shell and a timeout; return stdout, or None."""
    if not argv or not isinstance(argv[0], str):
        return None
    try:
        done = subprocess.run(
            list(argv),
            capture_output=True,
            text=True,
            # Not the locale's code page (cp1252 on many Windows machines).
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
            check=False,
            shell=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    text = done.stdout or ""
    return text if text.strip() else None


def safe_run(src: Sources, argv: Sequence[str], timeout: float = COMMAND_TIMEOUT) -> str | None:
    """``src.run`` that never raises: a timeout or a missing binary is None."""
    try:
        return src.run(argv, timeout)
    except (OSError, subprocess.TimeoutExpired, TypeError, ValueError):
        return None


def _which(name: str) -> str | None:
    # The path is only used to run the binary, never written into a report.
    from shutil import which

    return which(name)


def system_name(value: str | None = None) -> str:
    """``Linux``, ``Windows`` or ``Darwin`` — a family, never a host name."""
    raw = (value or "").strip() or _platform_system()
    lowered = raw.lower()
    if lowered.startswith("win"):
        return "Windows"
    if lowered in {"darwin", "macos", "mac os", "mac os x"}:
        return "Darwin"
    if lowered.startswith("linux") or lowered in {"freebsd", "openbsd", "netbsd"}:
        return "Linux" if lowered.startswith("linux") else raw
    return raw or "Linux"


def _platform_system() -> str:
    import platform

    return platform.system() or "Linux"


@dataclass
class Sources:
    """Every read this module makes: tests replace these, never the real ones."""

    system: str
    read_text: Callable[[str | Path], str | None] = _read_text
    list_dir: Callable[[str | Path], list[str]] = _list_dir
    run: Callable[[Sequence[str], float], str | None] = _run
    cpu_count: Callable[[], int | None] = os.cpu_count
    which: Callable[[str], str | None] = _which
    win_memory: Callable[[], tuple[int, int] | None] | None = None
    win_cpu: Callable[[], str | None] | None = None
    win_process_ram: Callable[[int], int | None] | None = None
    win_cores: Callable[[], CoreCounts | None] | None = None
    proc_root: Path = Path("/proc")
    sys_root: Path = Path("/sys")

    def proc(self, *parts: str | int) -> Path:
        return self.proc_root.joinpath(*(str(p) for p in parts))

    def sys(self, *parts: str | int) -> Path:
        return self.sys_root.joinpath(*(str(p) for p in parts))

    def text(self, path: str | Path) -> str | None:
        return self.read_text(path)


def default_sources(
    system: str | None = None,
    *,
    proc_root: Path = Path("/proc"),
    sys_root: Path = Path("/sys"),
) -> Sources:
    family = system_name(system)
    return Sources(
        system=family,
        proc_root=proc_root,
        sys_root=sys_root,
        win_memory=windows_memory if family == "Windows" else None,
        win_cpu=windows_cpu_name if family == "Windows" else None,
        win_process_ram=windows_process_ram if family == "Windows" else None,
        win_cores=windows_cores if family == "Windows" else None,
    )


# --- Windows (ctypes / winreg); imported only here so Linux tests stay clean ------


class MEMORYSTATUSEX(ctypes.Structure):
    """The structure ``GlobalMemoryStatusEx`` fills; ``dwLength`` must be set."""

    _fields_ = [
        ("dwLength", ctypes.c_uint32),
        ("dwMemoryLoad", ctypes.c_uint32),
        ("ullTotalPhys", ctypes.c_uint64),
        ("ullAvailPhys", ctypes.c_uint64),
        ("ullTotalPageFile", ctypes.c_uint64),
        ("ullAvailPageFile", ctypes.c_uint64),
        ("ullTotalVirtual", ctypes.c_uint64),
        ("ullAvailVirtual", ctypes.c_uint64),
        ("ullAvailExtendedVirtual", ctypes.c_uint64),
    ]


def memorystatus_length() -> int:
    return ctypes.sizeof(MEMORYSTATUSEX)


def windows_memory(
    call: Callable[[Any], int] | None = None,
) -> tuple[int, int] | None:
    """Total and available physical RAM in bytes, or None.

    ``call`` is ``kernel32.GlobalMemoryStatusEx``. Tests pass a stand-in
    that checks ``dwLength`` is set and fills the two sizes.
    """
    info = MEMORYSTATUSEX()
    info.dwLength = ctypes.sizeof(MEMORYSTATUSEX)
    if call is None:
        try:
            kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)  # type: ignore[attr-defined]
            call = kernel32.GlobalMemoryStatusEx
        except (AttributeError, OSError):
            return None
    try:
        ok = call(ctypes.byref(info))
    except OSError:
        return None
    if not ok:
        return None
    total = _finite_bytes(int(info.ullTotalPhys))
    avail = _finite_bytes(int(info.ullAvailPhys))
    if total is None:
        return None
    return total, avail if avail is not None else 0


@dataclass(frozen=True)
class CoreCounts:
    """Physical cores, and P/E cores when the processor has two kinds."""

    cores: int | None = None
    p_cores: int | None = None
    e_cores: int | None = None


# GetLogicalProcessorInformationEx: RelationProcessorCore, and the error that
# says "the buffer is too small" on the first (sizing) call.
RELATION_PROCESSOR_CORE = 0
ERROR_INSUFFICIENT_BUFFER = 122
# Each SYSTEM_LOGICAL_PROCESSOR_INFORMATION_EX starts with Relationship (DWORD)
# and Size (DWORD); for a core, PROCESSOR_RELATIONSHIP follows with Flags (BYTE)
# and EfficiencyClass (BYTE, Windows 10 and later; 0 on older systems).
_LPI_HEADER = 8
_LPI_EFFICIENCY_OFFSET = 9
# Far more than any real computer; a garbled buffer must not loop for long.
MAX_CORE_RECORDS = 4096
MAX_LPI_BYTES = 4 * 1024 * 1024


def parse_processor_cores(raw: bytes) -> CoreCounts | None:
    """Count the ``RelationProcessorCore`` records in a buffer that
    ``GetLogicalProcessorInformationEx`` filled.

    One record is one physical core. On a hybrid processor the cores have
    more than one ``EfficiencyClass``: the highest class is the performance
    cores (P), the others the efficient ones (E). With one class, P and E
    stay ``None``. A malformed buffer gives ``None``, never an exception.
    """
    if not isinstance(raw, bytes | bytearray) or len(raw) > MAX_LPI_BYTES:
        return None
    offset = 0
    classes: list[int] = []
    while offset + _LPI_HEADER <= len(raw) and len(classes) < MAX_CORE_RECORDS:
        relationship = int.from_bytes(raw[offset : offset + 4], "little")
        size = int.from_bytes(raw[offset + 4 : offset + 8], "little")
        if size < _LPI_HEADER or offset + size > len(raw):
            return None
        if relationship == RELATION_PROCESSOR_CORE:
            if size <= _LPI_EFFICIENCY_OFFSET:
                return None
            classes.append(raw[offset + _LPI_EFFICIENCY_OFFSET])
        offset += size
    if offset != len(raw) or not classes:
        return None
    if len(set(classes)) < 2:
        return CoreCounts(cores=len(classes))
    top = max(classes)
    p_cores = sum(1 for value in classes if value == top)
    return CoreCounts(cores=len(classes), p_cores=p_cores, e_cores=len(classes) - p_cores)


def windows_cores(
    call: Callable[[int, Any, Any], int] | None = None,
    last_error: Callable[[], int] | None = None,
) -> CoreCounts | None:
    """Physical (and P/E) cores on Windows, or None.

    ``call`` is ``kernel32.GetLogicalProcessorInformationEx`` and
    ``last_error`` is ``ctypes.get_last_error``; tests pass stand-ins that
    fill the buffer with invented records.
    """
    if call is None:
        try:
            kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)  # type: ignore[attr-defined]
            call = kernel32.GetLogicalProcessorInformationEx
            last_error = ctypes.get_last_error  # type: ignore[attr-defined]
        except (AttributeError, OSError):
            return None
    length = ctypes.c_uint32(0)
    try:
        if call(RELATION_PROCESSOR_CORE, None, ctypes.byref(length)):
            return None  # an empty answer cannot succeed
        if last_error is not None and last_error() != ERROR_INSUFFICIENT_BUFFER:
            return None
        if not 0 < length.value <= MAX_LPI_BYTES:
            return None
        buffer = ctypes.create_string_buffer(length.value)
        if not call(RELATION_PROCESSOR_CORE, buffer, ctypes.byref(length)):
            return None
        size = min(length.value, len(buffer.raw))
    except (OSError, TypeError, ValueError, ctypes.ArgumentError):
        return None
    return parse_processor_cores(buffer.raw[:size])


def windows_cpu_name() -> str | None:
    try:
        import winreg
    except ImportError:
        return None
    path = r"HARDWARE\DESCRIPTION\System\CentralProcessor\0"
    try:
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, path) as key:
            value, _kind = winreg.QueryValueEx(key, "ProcessorNameString")
    except OSError:
        return None
    if not isinstance(value, str):
        return None
    return parse_sysctl_text(value)


def windows_process_ram(pid: int) -> int | None:
    """Current working set of ``pid`` in bytes, or None."""
    if pid <= 0:
        return None
    try:
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)  # type: ignore[attr-defined]
        psapi = ctypes.WinDLL("psapi", use_last_error=True)  # type: ignore[attr-defined]
    except (AttributeError, OSError):
        return None
    process_query_limited = 0x1000
    handle = kernel32.OpenProcess(process_query_limited, False, pid)
    if not handle:
        return None
    try:
        counters = _PROCESS_MEMORY_COUNTERS_EX()
        counters.cb = ctypes.sizeof(counters)
        if not psapi.GetProcessMemoryInfo(handle, ctypes.byref(counters), counters.cb):
            return None
        return _finite_bytes(int(counters.WorkingSetSize))
    except OSError:
        return None
    finally:
        kernel32.CloseHandle(handle)


class _PROCESS_MEMORY_COUNTERS_EX(ctypes.Structure):
    _fields_ = [
        ("cb", ctypes.c_uint32),
        ("PageFaultCount", ctypes.c_uint32),
        ("PeakWorkingSetSize", ctypes.c_size_t),
        ("WorkingSetSize", ctypes.c_size_t),
        ("QuotaPeakPagedPoolUsage", ctypes.c_size_t),
        ("QuotaPagedPoolUsage", ctypes.c_size_t),
        ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t),
        ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
        ("PagefileUsage", ctypes.c_size_t),
        ("PeakPagefileUsage", ctypes.c_size_t),
        ("PrivateUsage", ctypes.c_size_t),
    ]


# --- collecting a snapshot --------------------------------------------------------


@dataclass(frozen=True)
class Hardware:
    """What a report may say about the computer: no identity, only hardware."""

    cpu: str | None = None
    cpu_threads: int | None = None
    cpu_cores: int | None = None
    p_cores: int | None = None
    e_cores: int | None = None
    ram_gb: float | None = None
    ram_free_gb: float | None = None
    gpu: str | None = None
    vram_gb: float | None = None
    system: str | None = None

    def as_meta(self) -> dict[str, Any]:
        """Fields for the report JSON (compatible with ``machine_info``)."""
        data = {
            "cpu": self.cpu,
            "cpu_threads": self.cpu_threads,
            "cpu_cores": self.cpu_cores,
            "p_cores": self.p_cores,
            "e_cores": self.e_cores,
            "ram_gb": self.ram_gb,
            "ram_free_gb": self.ram_free_gb,
            "gpu": self.gpu,
            "vram_gb": self.vram_gb,
            "system": self.system,
        }
        return scrub_meta({key: value for key, value in data.items() if value is not None})


def collect(*, sources: Sources | None = None, system: str | None = None) -> Hardware:
    """Read the processor, RAM and graphics. Never raises; missing fields are omitted."""
    src = sources or default_sources(system)
    try:
        family = system_name(src.system or system)
        if family == "Windows":
            hw = _collect_windows(src)
        elif family == "Darwin":
            hw = _collect_macos(src)
        else:
            hw = _collect_linux(src)
        # nvidia-smi, when it answers, fills in a product name and VRAM on any OS.
        gpus = _nvidia_gpus(src)
        if gpus:
            hw = _with_gpus(hw, gpus)
        return hw
    except Exception:  # a report must still be written if a reader fails
        return Hardware(system=system_name(getattr(src, "system", system)))


def _with_gpus(hw: Hardware, gpus: list[GpuReading]) -> Hardware:
    names = "; ".join(gpu.name for gpu in gpus)
    totals = [gpu.total for gpu in gpus if gpu.total]
    vram = bytes_to_gb(sum(totals)) if totals else hw.vram_gb
    return Hardware(
        cpu=hw.cpu,
        cpu_threads=hw.cpu_threads,
        cpu_cores=hw.cpu_cores,
        p_cores=hw.p_cores,
        e_cores=hw.e_cores,
        ram_gb=hw.ram_gb,
        ram_free_gb=hw.ram_free_gb,
        gpu=names or hw.gpu,
        vram_gb=vram,
        system=hw.system,
    )


def _collect_linux(src: Sources) -> Hardware:
    cpu, threads_from_cpuinfo = _linux_cpu_name(src)
    threads = src.cpu_count() or threads_from_cpuinfo
    cores = _linux_physical_cores(src)
    p_cores, e_cores = _linux_hybrid_cores(src)
    total, available = parse_meminfo(src.text(src.proc("meminfo")) or "")
    gpu, vram = _linux_sysfs_gpu(src)
    return Hardware(
        cpu=cpu,
        cpu_threads=threads or None,
        cpu_cores=cores,
        p_cores=p_cores,
        e_cores=e_cores,
        ram_gb=bytes_to_gb(total),
        ram_free_gb=bytes_to_gb(available),
        gpu=gpu,
        vram_gb=bytes_to_gb(vram) if vram else None,
        system="Linux",
    )


def _linux_cpu_name(src: Sources) -> tuple[str | None, int | None]:
    text = src.text(src.proc("cpuinfo")) or ""
    name = None
    threads = 0
    for line in text.splitlines():
        key, sep, value = line.partition(":")
        if not sep:
            continue
        key, value = key.strip(), value.strip()
        if key == "model name" and not name:
            name = parse_sysctl_text(value)
        elif key == "processor":
            threads += 1
    return name, threads or None


def _linux_physical_cores(src: Sources) -> int | None:
    """Unique ``thread_siblings_list`` under ``/sys/devices/system/cpu``."""
    groups = _sibling_groups(src, _linux_cpu_index_names(src))
    return len(groups) or None


def _linux_cpu_index_names(src: Sources) -> list[str]:
    names = []
    for name in src.list_dir(src.sys("devices", "system", "cpu")):
        if re.fullmatch(r"cpu\d+", name):
            names.append(name)
    return names


def _sibling_groups(src: Sources, cpu_names: Sequence[str]) -> set[str]:
    groups: set[str] = set()
    for name in cpu_names:
        text = src.text(
            src.sys("devices", "system", "cpu", name, "topology", "thread_siblings_list")
        )
        raw = (text or "").strip() or name
        groups.add(raw)
    return groups


def _linux_hybrid_cores(src: Sources) -> tuple[int | None, int | None]:
    """P and E cores when both ``cpu_core`` and ``cpu_atom`` lists exist.

    The lists are logical CPUs. The count is the number of unique sibling
    groups among them, i.e. physical cores, not threads. If only one of
    the two lists is present, both fields stay None: that is a regular
    (non-hybrid) PMU, not "N P-cores and 0 E-cores".
    """
    p_list = src.text(src.sys("bus", "event_source", "devices", "cpu_core", "cpus"))
    e_list = src.text(src.sys("bus", "event_source", "devices", "cpu_atom", "cpus"))
    if p_list is None or e_list is None:
        return None, None
    p_cpus = _cpus_from_list(p_list)
    e_cpus = _cpus_from_list(e_list)
    if p_cpus is None or e_cpus is None:
        return None, None
    p_cores = _cores_in_group(src, p_cpus)
    e_cores = _cores_in_group(src, e_cpus)
    if not p_cores or not e_cores:
        return None, None
    return p_cores, e_cores


def _cpus_from_list(text: str) -> set[int] | None:
    """The set of CPU numbers in a sysfs list, or None if the list is unreadable."""
    count = parse_cpu_list(text)
    if count is None:
        return None
    seen: set[int] = set()
    for raw in text.split(","):
        part = raw.strip()
        match = _CPU_LIST_PART.fullmatch(part)
        if not match:
            continue
        start = int(match.group(1))
        end = int(match.group(2)) if match.group(2) is not None else start
        seen.update(range(start, end + 1))
    return seen or None


def _cores_in_group(src: Sources, cpus: set[int]) -> int | None:
    names = [f"cpu{n}" for n in sorted(cpus)]
    groups = _sibling_groups(src, names)
    return len(groups) or None


def _linux_sysfs_gpu(src: Sources) -> tuple[str | None, int | None]:
    """A graphics name and total VRAM from ``/proc/driver/nvidia`` or DRM sysfs."""
    nvidia = _linux_nvidia_proc(src)
    cards = _linux_drm_cards(src)
    if nvidia:
        name, total, _used = _join_gpus(nvidia)
        return name, total
    if cards:
        name, total, _used = _join_gpus(cards)
        return name, total
    return None, None


def _join_gpus(gpus: list[GpuReading]) -> tuple[str, int | None, int | None]:
    names = "; ".join(gpu.name for gpu in gpus)
    totals = [gpu.total for gpu in gpus if gpu.total is not None]
    useds = [gpu.used for gpu in gpus if gpu.used is not None]
    total = sum(totals) if totals else None
    used = sum(useds) if useds else None
    return names, total, used


def _linux_nvidia_proc(src: Sources) -> list[GpuReading]:
    root = src.proc("driver", "nvidia", "gpus")
    found: list[GpuReading] = []
    for name in src.list_dir(root):
        text = src.text(root / name / "information") or ""
        model = None
        for line in text.splitlines():
            key, sep, value = line.partition(":")
            if sep and key.strip().lower() == "model":
                model = parse_sysctl_text(value)
                break
        if model:
            found.append(GpuReading(model))
    return found


def _linux_drm_cards(src: Sources) -> list[GpuReading]:
    found: list[GpuReading] = []
    drm = src.sys("class", "drm")
    for name in src.list_dir(drm):
        if not re.fullmatch(r"card\d+", name):
            continue
        device = drm / name / "device"
        total = _finite_bytes(_sysfs_int(src, device / "mem_info_vram_total"))
        used = _finite_bytes(_sysfs_int(src, device / "mem_info_vram_used"))
        label = parse_sysctl_text(src.text(device / "product_name") or "") or parse_sysctl_text(
            src.text(device / "label") or ""
        )
        if not label:
            vendor = _pci_vendor(src, device / "vendor")
            label = vendor
        if not label and total is None:
            continue
        found.append(GpuReading(label or "GPU", total, used))
    return found


def _sysfs_int(src: Sources, path: Path) -> int | None:
    text = (src.text(path) or "").strip()
    if not text:
        return None
    try:
        # DRM memory files are decimal bytes; vendor files may be 0x10de.
        return int(text, 0)
    except ValueError:
        return None


def _pci_vendor(src: Sources, path: Path) -> str | None:
    value = _sysfs_int(src, path)
    if value is None:
        return None
    return _PCI_VENDOR.get(value, "GPU")


def _collect_macos(src: Sources) -> Hardware:
    cpu = parse_sysctl_text(_sysctl(src, "machdep.cpu.brand_string") or "")
    threads = parse_sysctl_int(_sysctl(src, "hw.logicalcpu") or "") or src.cpu_count()
    cores = parse_sysctl_int(_sysctl(src, "hw.physicalcpu") or "")
    mem = parse_sysctl_int(_sysctl(src, "hw.memsize") or "")
    pagesize = parse_sysctl_int(_sysctl(src, "hw.pagesize") or "")
    free_pages = parse_sysctl_int(_sysctl(src, "vm.page_free_count") or "")
    free = None
    if pagesize and free_pages is not None:
        free = _finite_bytes(pagesize * free_pages)
    return Hardware(
        cpu=cpu,
        cpu_threads=threads or None,
        cpu_cores=cores,
        ram_gb=bytes_to_gb(mem),
        ram_free_gb=bytes_to_gb(free),
        system="Darwin",
    )


def _sysctl(src: Sources, key: str) -> str | None:
    # One key at a time: a missing key must not hide the others.
    return safe_run(src, ("sysctl", "-n", key), COMMAND_TIMEOUT)


def _collect_windows(src: Sources) -> Hardware:
    cpu = None
    if src.win_cpu is not None:
        try:
            cpu = parse_sysctl_text(src.win_cpu() or "") or None
        except OSError:
            cpu = None
    cores = CoreCounts()
    if src.win_cores is not None:
        try:
            cores = src.win_cores() or CoreCounts()
        except (OSError, TypeError, ValueError):
            cores = CoreCounts()
    total = available = None
    if src.win_memory is not None:
        try:
            pair = src.win_memory()
        except OSError:
            pair = None
        if pair:
            total, available = pair
    return Hardware(
        cpu=cpu,
        cpu_threads=src.cpu_count() or None,
        cpu_cores=cores.cores,
        p_cores=cores.p_cores,
        e_cores=cores.e_cores,
        ram_gb=bytes_to_gb(total),
        ram_free_gb=bytes_to_gb(available),
        system="Windows",
    )


def _nvidia_gpus(src: Sources) -> list[GpuReading]:
    text = safe_run(src, _NVIDIA_QUERY, COMMAND_TIMEOUT)
    if not text:
        return []
    return parse_nvidia_smi(text)


# --- sampler, once a second -------------------------------------------------------


class Sampler:
    """Once a second: lowest free RAM, peak RAM of the server, peak VRAM."""

    def __init__(
        self,
        server_pid: int | None = None,
        *,
        interval: float = SAMPLE_INTERVAL,
        sources: Sources | None = None,
    ) -> None:
        self.server_pid = server_pid if isinstance(server_pid, int) and server_pid > 0 else None
        self._interval = interval if interval > 0 else SAMPLE_INTERVAL
        self._sources = sources or default_sources()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._lock = threading.Lock()
        self._nvidia_ok = True
        self.min_free_ram_gb: float | None = None
        self.peak_server_ram_mb: float | None = None
        self.peak_anon_mb: float | None = None
        self.peak_vram_mb: float | None = None

    def sample(self) -> None:
        free = self._free_ram_gb()
        server = self._server_ram_mb()
        anon = self._server_anon_mb()
        vram = self._vram_used_mb()
        with self._lock:
            if free is not None:
                self.min_free_ram_gb = (
                    free if self.min_free_ram_gb is None else min(self.min_free_ram_gb, free)
                )
            if server is not None:
                self.peak_server_ram_mb = (
                    server
                    if self.peak_server_ram_mb is None
                    else max(self.peak_server_ram_mb, server)
                )
            if anon is not None:
                self.peak_anon_mb = (
                    anon if self.peak_anon_mb is None else max(self.peak_anon_mb, anon)
                )
            if vram is not None:
                self.peak_vram_mb = (
                    vram if self.peak_vram_mb is None else max(self.peak_vram_mb, vram)
                )

    def _free_ram_gb(self) -> float | None:
        src = self._sources
        family = system_name(src.system)
        try:
            if family == "Windows":
                if src.win_memory is None:
                    return None
                pair = src.win_memory()
                return bytes_to_gb(pair[1]) if pair else None
            if family == "Darwin":
                pagesize = parse_sysctl_int(_sysctl(src, "hw.pagesize") or "")
                free_pages = parse_sysctl_int(_sysctl(src, "vm.page_free_count") or "")
                if not pagesize or free_pages is None:
                    return None
                return bytes_to_gb(_finite_bytes(pagesize * free_pages))
            _total, available = parse_meminfo(src.text(src.proc("meminfo")) or "")
            return bytes_to_gb(available)
        except (OSError, TypeError, ValueError):
            return None

    def _server_ram_mb(self) -> float | None:
        if self.server_pid is None:
            return None
        src = self._sources
        family = system_name(src.system)
        try:
            if family == "Windows":
                if src.win_process_ram is None:
                    return None
                return bytes_to_mb(src.win_process_ram(self.server_pid))
            if family == "Darwin":
                text = safe_run(
                    src,
                    ("ps", "-o", "rss=", "-p", str(self.server_pid)),
                    COMMAND_TIMEOUT,
                )
                kib = parse_sysctl_int((text or "").strip())
                return bytes_to_mb(kib_to_bytes(kib))
            return _status_kb_to_mb(src, self.server_pid, "VmRSS")
        except (OSError, TypeError, ValueError):
            return None

    def _server_anon_mb(self) -> float | None:
        if self.server_pid is None or system_name(self._sources.system) != "Linux":
            return None
        try:
            return _status_kb_to_mb(self._sources, self.server_pid, "RssAnon")
        except (OSError, TypeError, ValueError):
            return None

    def _vram_used_mb(self) -> float | None:
        src = self._sources
        if self._nvidia_ok:
            text = safe_run(src, _NVIDIA_QUERY, COMMAND_TIMEOUT)
            if text:
                useds = [gpu.used for gpu in parse_nvidia_smi(text) if gpu.used is not None]
                if useds:
                    return bytes_to_mb(sum(useds))
            else:
                # Missing binary or a timeout: do not block every later sample.
                self._nvidia_ok = False
        if system_name(src.system) == "Linux":
            useds = [gpu.used for gpu in _linux_drm_cards(src) if gpu.used is not None]
            if useds:
                return bytes_to_mb(sum(useds))
        return None

    def as_meta(self) -> dict[str, Any]:
        data: dict[str, Any] = {}
        if self.min_free_ram_gb is not None:
            data["min_free_ram_gb"] = self.min_free_ram_gb
        if self.peak_server_ram_mb is not None:
            data["server_rss_peak_mb"] = self.peak_server_ram_mb
        if self.peak_anon_mb is not None:
            data["server_anon_peak_mb"] = self.peak_anon_mb
        if self.peak_vram_mb is not None:
            data["peak_vram_mb"] = self.peak_vram_mb
        if below_swap_warning(self.min_free_ram_gb):
            data["swap_warning"] = True
        return scrub_meta(data)

    def _run(self) -> None:
        while not self._stop.is_set():
            self.sample()
            self._stop.wait(self._interval)

    def __enter__(self) -> Sampler:
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._thread.start()
        return self

    def __exit__(self, *exc: object) -> None:
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=max(self._interval * 2, 1.0))
        self.sample()


def _status_kb_to_mb(src: Sources, pid: int, key: str) -> float | None:
    text = src.text(src.proc(str(pid), "status")) or ""
    match = re.search(rf"^{re.escape(key)}:\s+(\d+)\s+kB", text, re.M)
    if not match:
        return None
    return bytes_to_mb(kib_to_bytes(int(match.group(1))))


def linux_vmhwm_mb(pid: int, *, sources: Sources | None = None) -> float | None:
    """Peak resident memory (Linux ``VmHWM``), in MB, or None."""
    src = sources or default_sources("Linux")
    if pid <= 0:
        return None
    try:
        return _status_kb_to_mb(src, pid, "VmHWM")
    except (OSError, TypeError, ValueError):
        return None


def server_peak_mb(sampler: Sampler, *, vmhwm: float | None = None) -> float | None:
    """The field ``server_peak_mb``: VmHWM when known, otherwise the sampled peak."""
    if vmhwm is not None:
        return vmhwm
    return sampler.peak_server_ram_mb


def for_results_meta(
    snapshot: Hardware | None = None,
    sampler: Sampler | None = None,
    *,
    extra: Mapping[str, Any] | None = None,
    server_peak: float | None = None,
) -> dict[str, Any]:
    """Fields to put in report JSON, including the D104 ``meta`` once that lands.

    This module does not import ``gloxi.bench.results``: it only builds a
    dict the caller can pass as the extra fields of ``make_meta``.
    """
    data: dict[str, Any] = {}
    if snapshot is not None:
        data.update(snapshot.as_meta())
    if sampler is not None:
        data.update(sampler.as_meta())
        peak = server_peak_mb(sampler, vmhwm=server_peak)
        if peak is not None:
            data["server_peak_mb"] = peak
    elif server_peak is not None:
        data["server_peak_mb"] = server_peak
    if extra:
        data.update(extra)
    return scrub_meta(data)


class MachineWatch:
    """The hardware of one run: a snapshot at the start and the sampler until the end.

        with hardware.MachineWatch(server_pid) as watch:
            ...  # the run
        meta = watch.meta()  # for the results JSON
        text = watch.markdown(text)  # the extra lines in the Markdown report

    ``meta()`` has the processor, RAM, graphics, the lowest free RAM, the peak
    RAM of the server process, the peak VRAM and ``swap_warning``; never a
    machine name, a user name or a home-folder path. A reader that fails
    leaves its field out; the run itself is never stopped by it.
    """

    def __init__(
        self,
        server_pid: int | None = None,
        *,
        sources: Sources | None = None,
        interval: float = SAMPLE_INTERVAL,
    ) -> None:
        self._sources = sources
        self.server_pid = server_pid if isinstance(server_pid, int) and server_pid > 0 else None
        self.sampler = Sampler(self.server_pid, interval=interval, sources=sources)
        self.snapshot: Hardware | None = None
        self.vmhwm_mb: float | None = None

    def __enter__(self) -> MachineWatch:
        self.snapshot = collect(sources=self._sources)
        self.sampler.__enter__()
        return self

    def __exit__(self, *exc: object) -> None:
        self.sampler.__exit__(*exc)
        family = system_name(getattr(self.sampler._sources, "system", None))
        if self.server_pid is not None and family == "Linux":
            self.vmhwm_mb = linux_vmhwm_mb(self.server_pid, sources=self.sampler._sources)

    def meta(self) -> dict[str, Any]:
        return for_results_meta(self.snapshot, self.sampler, server_peak=self.vmhwm_mb)

    def markdown(self, report: str) -> str:
        return inject_markdown(report, self.meta())


# --- Markdown ---------------------------------------------------------------------


def markdown_lines(meta: Mapping[str, Any]) -> list[str]:
    """Extra Markdown lines for GPU, free RAM, peaks, and the swap warning."""
    lines: list[str] = []
    gpu = meta.get("gpu")
    vram = meta.get("vram_gb")
    if gpu or vram is not None:
        if gpu and vram is not None:
            lines.append(f"- Відеокарта: {gpu}, {vram} ГБ VRAM")
        elif gpu:
            lines.append(f"- Відеокарта: {gpu}")
        else:
            lines.append(f"- Відеокарта: {vram} ГБ VRAM")
    if meta.get("min_free_ram_gb") is not None:
        lines.append(f"- Мінімум вільної RAM за прогін: {meta['min_free_ram_gb']} ГБ")
    peak = meta.get("server_peak_mb", meta.get("server_rss_peak_mb"))
    if peak is not None:
        lines.append(f"- Пік RAM процесу сервера: {peak} МБ")
    if meta.get("peak_vram_mb") is not None:
        lines.append(f"- Пік VRAM за прогін: {meta['peak_vram_mb']} МБ")
    if below_swap_warning(
        meta["min_free_ram_gb"] if isinstance(meta.get("min_free_ram_gb"), int | float) else None
    ):
        lines.append(f"- Увага: {SWAP_WARNING}")
    return lines


def machine_line_suffix(meta: Mapping[str, Any]) -> str | None:
    """A ``(N P + M E)`` fragment when hybrid core counts are known."""
    p_cores, e_cores = meta.get("p_cores"), meta.get("e_cores")
    if isinstance(p_cores, int) and isinstance(e_cores, int) and p_cores and e_cores:
        return f"({p_cores} P + {e_cores} E)"
    return None


def inject_markdown(report: str, meta: Mapping[str, Any]) -> str:
    """Insert the extra hardware lines into an existing Markdown report."""
    extra = markdown_lines(meta)
    suffix = machine_line_suffix(meta)
    if not extra and not suffix:
        return report if report.endswith("\n") or report == "" else report + "\n"
    lines = report.splitlines()
    inserted = False
    out: list[str] = []
    for line in lines:
        if suffix and line.startswith("- Машина:") and suffix not in line:
            # Put the P/E counts just after the thread count, when the line has one.
            if " потоків" in line:
                line = line.replace(" потоків", f" потоків {suffix}", 1)
            else:
                line = f"{line} {suffix}"
        out.append(line)
        if line.startswith("- Машина:") and not inserted:
            out.extend(extra)
            inserted = True
    if not inserted and extra:
        out = _insert_after_first_blank(out, extra)
    text = "\n".join(out)
    return text + "\n"


def _insert_after_first_blank(lines: list[str], extra: list[str]) -> list[str]:
    for index, line in enumerate(lines):
        if line == "":
            return lines[: index + 1] + extra + lines[index + 1 :]
    return extra + lines
