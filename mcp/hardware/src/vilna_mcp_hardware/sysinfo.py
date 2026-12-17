# SPDX-License-Identifier: Apache-2.0
"""What the kernel says about this computer, read from /sys and /proc.

Everything is read from files under ``root`` (``/`` on a real computer, a
folder of fake files in the tests). Nothing is run, nothing goes on the
network. Serial numbers, MAC addresses, IP addresses, network names, the
computer name and the user name are never read, so they cannot be shown.
"""

from __future__ import annotations

import contextlib
import json
import os
import re
import subprocess
import time
from collections.abc import Callable
from pathlib import Path

MAX_READ = 64 * 1024
MAX_DEVICES = 64

PCI_IDS = ("usr/share/hwdata/pci.ids", "usr/share/misc/pci.ids", "usr/share/pci.ids")

# PCI base classes (the upper 8 bits of the class file) that are worth showing.
PCI_DISPLAY = 0x03
PCI_NETWORK = 0x02
PCI_ACCELERATOR = 0x12

DRIVERS_NOTE = (
    "On Vilna the drivers come with the kernel and the system updates; there is "
    "no separate driver to download. Updating the system updates them too."
)


def read(path: Path) -> str:
    """The text of a small file, or an empty string if it cannot be read."""
    try:
        with path.open("rb") as f:
            return f.read(MAX_READ).decode("utf-8", "replace").strip()
    except (OSError, ValueError):
        return ""


def read_int(path: Path) -> int | None:
    text = read(path)
    try:
        return int(text, 0)
    except ValueError:
        return None


def hex_id(text: str) -> str:
    text = text.strip().lower()
    if text.startswith("0x"):
        text = text[2:]
    return text.zfill(4)[-4:] if re.fullmatch(r"[0-9a-f]{1,4}", text) else ""


def driver_of(dev: Path) -> str:
    """The kernel driver bound to a device: the name of the folder its ``driver`` link points to."""
    try:
        return (dev / "driver").resolve().name if (dev / "driver").exists() else ""
    except OSError:
        return ""


def _find(root: Path, candidates: tuple[str, ...]) -> Path | None:
    for rel in candidates:
        p = root / rel
        if p.is_file():
            return p
    return None


def pci_names(root: Path, wanted: set[tuple[str, str]]) -> dict[tuple[str, str], tuple[str, str]]:
    """Names for the ``wanted`` (vendor, device) ids, read from hwdata's pci.ids."""
    path = _find(root, PCI_IDS)
    found: dict[tuple[str, str], tuple[str, str]] = {}
    if path is None or not wanted:
        return found
    vendors = {v for v, _ in wanted}
    vendor = ""
    vendor_name = ""
    try:
        with path.open("r", encoding="utf-8", errors="replace") as f:
            for line in f:
                if line.startswith("#") or not line.strip():
                    continue
                if not line.startswith("\t"):
                    parts = line.split(None, 1)
                    vendor = parts[0].lower() if len(parts) == 2 else ""
                    vendor_name = parts[1].strip() if len(parts) == 2 else ""
                    if vendor in vendors:
                        continue
                    vendor = ""
                elif vendor and not line.startswith("\t\t"):
                    parts = line.strip().split(None, 1)
                    if len(parts) == 2 and (vendor, parts[0].lower()) in wanted:
                        found[(vendor, parts[0].lower())] = (vendor_name, parts[1].strip())
    except OSError:
        return found
    return found


def os_name(root: Path) -> str:
    for line in read(root / "etc/os-release").splitlines():
        if line.startswith("PRETTY_NAME="):
            return line.partition("=")[2].strip().strip('"')
    return ""


def cpu(root: Path) -> tuple[str, int]:
    """The processor model and the number of logical processors."""
    name = ""
    count = 0
    for line in read(root / "proc/cpuinfo").splitlines():
        key, _, value = line.partition(":")
        key = key.strip()
        if key == "processor":
            count += 1
        elif key in ("model name", "Model", "Hardware") and not name:
            name = value.strip()
    return name, count


def memory_gib(root: Path) -> float:
    for line in read(root / "proc/meminfo").splitlines():
        if line.startswith("MemTotal:"):
            m = re.search(r"\d+", line)
            if m:
                return round(int(m.group()) / 1024 / 1024, 1)
    return 0.0


def model(root: Path) -> str:
    """Maker and model of the computer (DMI), without the serial number."""
    dmi = root / "sys/class/dmi/id"
    vendor = read(dmi / "sys_vendor")
    product = read(dmi / "product_name")
    version = read(dmi / "product_version")
    text = " ".join(p for p in (vendor, product) if p)
    if version and version.lower() not in ("none", "n/a", "default string") and version not in text:
        text = f"{text} {version}".strip()
    return text


def _kind_of(cls: int, driver: str) -> str:
    base = cls >> 8
    if base == PCI_DISPLAY:
        return "graphics"
    if base == PCI_NETWORK:
        return "network"
    if base == PCI_ACCELERATOR or driver in ("amdxdna", "intel_vpu", "ivpu"):
        return "npu"
    if cls >> 8 == 0x04 and (cls & 0xFF00) == 0x0400 or cls in (0x040300,):
        return "sound"
    return ""


def pci_devices(root: Path) -> list[dict]:
    """Graphics, network, NPU and sound devices on the PCI bus, each with its kernel driver."""
    base = root / "sys/bus/pci/devices"
    rows: list[dict] = []
    if not base.is_dir():
        return rows
    try:
        entries = sorted(base.iterdir())[:512]
    except OSError:
        return rows
    for dev in entries:
        cls = read_int(dev / "class")
        if cls is None:
            continue
        driver = driver_of(dev)
        kind = _kind_of(cls, driver)
        if not kind:
            continue
        vendor, device = hex_id(read(dev / "vendor")), hex_id(read(dev / "device"))
        rows.append({"kind": kind, "ids": f"{vendor}:{device}", "driver": driver})
    names = pci_names(root, {tuple(r["ids"].split(":")) for r in rows})  # type: ignore[misc]
    for r in rows:
        v, d = r["ids"].split(":")
        vendor_name, device_name = names.get((v, d), ("", ""))
        r["name"] = f"{vendor_name} {device_name}".strip() if device_name else ""
    return rows[:MAX_DEVICES]


def _wireless_levels(root: Path) -> dict[str, dict]:
    """Link quality and signal level from /proc/net/wireless, per interface."""
    out: dict[str, dict] = {}
    for line in read(root / "proc/net/wireless").splitlines()[2:]:
        name, _, rest = line.partition(":")
        fields = rest.split()
        if len(fields) < 3:
            continue
        try:
            quality = float(fields[1].rstrip("."))
            level = float(fields[2].rstrip("."))
        except ValueError:
            continue
        out[name.strip()] = {"link_quality": int(quality), "signal_dbm": int(level)}
    return out


def network_interfaces(root: Path) -> list[dict]:
    """Network adapters: kind, state, link speed, driver. No addresses, no network names."""
    base = root / "sys/class/net"
    rows: list[dict] = []
    if not base.is_dir():
        return rows
    wireless = _wireless_levels(root)
    try:
        entries = sorted(base.iterdir())[:MAX_DEVICES]
    except OSError:
        return rows
    for iface in entries:
        dev = iface / "device"
        if iface.name == "lo" or not dev.exists():
            continue  # loopback, bridges, VPN and container interfaces have no device behind them
        is_wifi = (iface / "wireless").exists() or (iface / "phy80211").exists()
        row: dict = {
            "interface": iface.name,
            "kind": "wifi" if is_wifi else "ethernet",
            "state": read(iface / "operstate") or "unknown",
            "driver": driver_of(dev),
            "ids": ":".join(
                p for p in (hex_id(read(dev / "vendor")), hex_id(read(dev / "device"))) if p
            ),
        }
        speed = read_int(iface / "speed")
        if speed is not None and speed > 0:
            row["link_speed_mbit"] = speed
            duplex = read(iface / "duplex")
            if duplex in ("full", "half"):
                row["duplex"] = duplex
        if is_wifi and iface.name in wireless:
            row.update(wireless[iface.name])
        rows.append(row)
    names = pci_names(root, {tuple(r["ids"].split(":")) for r in rows if r["ids"].count(":") == 1})  # type: ignore[misc]
    for r in rows:
        if r["ids"].count(":") == 1:
            v, d = r["ids"].split(":")
            vendor_name, device_name = names.get((v, d), ("", ""))
            if device_name:
                r["name"] = f"{vendor_name} {device_name}".strip()
    return rows


def hardware(root: Path) -> dict:
    cpu_name, threads = cpu(root)
    return {
        "system": os_name(root),
        "kernel": read(root / "proc/sys/kernel/osrelease"),
        "model": model(root),
        "cpu": cpu_name,
        "cpu_threads": threads,
        "memory_gib": memory_gib(root),
        "devices": pci_devices(root),
        "network_adapters": network_interfaces(root),
        "drivers_note": DRIVERS_NOTE,
    }


def network(root: Path) -> dict:
    adapters = network_interfaces(root)
    return {
        "adapters": adapters,
        "internet_speed": (
            "not measured: only the speed of the link to the router or the access point is "
            "known. To tell whether a slow internet comes from the Wi-Fi or from the provider, "
            "compare link_speed_mbit with the download speed of speedtest_run, if the person "
            "asks for that test"
        ),
        "drivers_note": DRIVERS_NOTE,
    }


# -- health: disk, memory, battery -------------------------------------------

REAL_FILESYSTEMS = {"btrfs", "ext4", "ext3", "xfs", "f2fs", "vfat", "exfat", "ntfs3", "ntfs"}
LOW_DISK_FRACTION = 0.10
LOW_DISK_GIB = 5.0
LOW_MEMORY_FRACTION = 0.10
WORN_BATTERY_PERCENT = 70
GIB = 1024**3


def _meminfo(root: Path) -> dict[str, int]:
    out: dict[str, int] = {}
    for line in read(root / "proc/meminfo").splitlines():
        m = re.match(r"(\w+):\s+(\d+)", line)
        if m:
            out[m.group(1)] = int(m.group(2)) * 1024
    return out


def disks(root: Path, statvfs: Callable[[str], os.statvfs_result] = os.statvfs) -> list[dict]:
    """Free space of the mounted disks (one row per device, the shortest mount point)."""
    seen: dict[str, str] = {}
    for line in read(root / "proc/mounts").splitlines():
        parts = line.split()
        if len(parts) < 3 or parts[2] not in REAL_FILESYSTEMS:
            continue
        device, mount = parts[0], parts[1].replace("\\040", " ")
        if device not in seen or len(mount) < len(seen[device]):
            seen[device] = mount
    rows = []
    for mount in sorted(seen.values())[:MAX_DEVICES]:
        try:
            st = statvfs(mount)
        except (OSError, ValueError):
            continue
        total = st.f_blocks * st.f_frsize
        free = st.f_bavail * st.f_frsize
        if total <= 0:
            continue
        rows.append(
            {
                "mount": mount,
                "total_gib": round(total / GIB, 1),
                "free_gib": round(free / GIB, 1),
                "free_percent": round(100 * free / total),
            }
        )
    return rows


def memory_state(root: Path) -> dict:
    info = _meminfo(root)
    total = info.get("MemTotal", 0)
    avail = info.get("MemAvailable", 0)
    swap = info.get("SwapTotal", 0)
    swap_used = swap - info.get("SwapFree", swap)
    out = {
        "total_gib": round(total / GIB, 1),
        "available_gib": round(avail / GIB, 1),
        "available_percent": round(100 * avail / total) if total else 0,
        "swap_total_gib": round(swap / GIB, 1),
        "swap_used_gib": round(max(swap_used, 0) / GIB, 1),
    }
    for line in read(root / "proc/pressure/memory").splitlines():
        m = re.match(r"some .*avg10=([0-9.]+)", line)
        if m:
            out["waiting_for_memory_percent"] = round(float(m.group(1)))
    return out


def batteries(root: Path) -> list[dict]:
    rows = []
    base = root / "sys/class/power_supply"
    try:
        names = sorted(p.name for p in base.iterdir() if p.name.startswith("BAT"))
    except OSError:
        return rows
    for name in names[:4]:
        d = base / name
        full = read_int(d / "energy_full") or read_int(d / "charge_full")
        design = read_int(d / "energy_full_design") or read_int(d / "charge_full_design")
        row: dict = {"status": read(d / "status") or "unknown"}
        cap = read_int(d / "capacity")
        if cap is not None:
            row["charge_percent"] = cap
        if full and design:
            row["health_percent"] = min(100, round(100 * full / design))
        cycles = read_int(d / "cycle_count")
        if cycles:
            row["cycles"] = cycles
        rows.append(row)
    return rows


def uptime_hours(root: Path) -> float | None:
    try:
        return round(float(read(root / "proc/uptime").split()[0]) / 3600, 1)
    except (IndexError, ValueError):
        return None


def health(root: Path, statvfs: Callable[[str], os.statvfs_result] = os.statvfs) -> dict:
    """Disk space, memory, battery wear and uptime, with the things worth a word.

    ``attention`` lists only what is wrong; an empty list means nothing is.
    """
    disk_rows = disks(root, statvfs)
    mem = memory_state(root)
    bats = batteries(root)
    attention = []
    for d in disk_rows:
        if d["free_gib"] < LOW_DISK_GIB or d["free_percent"] < LOW_DISK_FRACTION * 100:
            attention.append({"kind": "disk_almost_full", "mount": d["mount"],
                              "free_gib": d["free_gib"]})  # fmt: skip
    if mem["total_gib"] and mem["available_percent"] < LOW_MEMORY_FRACTION * 100:
        attention.append({"kind": "memory_low", "available_gib": mem["available_gib"]})
    if mem["swap_total_gib"] and mem["swap_used_gib"] > mem["swap_total_gib"] / 2:
        attention.append({"kind": "swap_busy", "swap_used_gib": mem["swap_used_gib"]})
    if mem.get("waiting_for_memory_percent", 0) >= 10:
        attention.append({"kind": "slow_for_memory", "percent": mem["waiting_for_memory_percent"]})
    for b in bats:
        if b.get("health_percent", 100) < WORN_BATTERY_PERCENT:
            attention.append({"kind": "battery_worn", "health_percent": b["health_percent"]})
    return {
        "disks": disk_rows,
        "memory": mem,
        "batteries": bats,
        "uptime_hours": uptime_hours(root),
        "attention": attention,
        "not_checked": "updates waiting, temperature and fans (failed services: hardware_services)",
    }


# --- hardware_now: what loads the computer right now ------------------------

SAMPLE_SECONDS = 0.5
BUSY_CPU_PERCENT = 90
TOP_PROGRAMS = 5
MAX_PROCESSES = 4000
_PROGRAM_NAME = re.compile(r"[^\w.+@:-]")


def _cpu_times(root: Path) -> tuple[int, int] | None:
    """(busy, total) jiffies of all processors from the first line of /proc/stat."""
    for line in read(root / "proc/stat").splitlines():
        if line.startswith("cpu "):
            try:
                f = [int(x) for x in line.split()[1:9]]
            except ValueError:
                return None
            idle = f[3] + (f[4] if len(f) > 4 else 0)
            total = sum(f)
            return total - idle, total
    return None


def _processes(root: Path) -> dict[int, tuple[str, int, int]]:
    """pid -> (program name, CPU jiffies, resident bytes) for programs with memory.

    Only the short program name (``comm``) is read, never the command line,
    its arguments or the owner, and kernel threads (no memory) are left out.
    """
    out: dict[int, tuple[str, int, int]] = {}
    try:
        pids = [int(p.name) for p in (root / "proc").iterdir() if p.name.isdigit()]
    except OSError:
        return out
    page = 4096
    with contextlib.suppress(ValueError, OSError):
        page = os.sysconf("SC_PAGE_SIZE")
    for pid in sorted(pids)[:MAX_PROCESSES]:
        if pid == os.getpid():
            continue
        stat = read(root / f"proc/{pid}/stat")
        end = stat.rfind(")")
        start = stat.find("(")
        if start < 0 or end < start:
            continue
        rest = stat[end + 2 :].split()
        try:
            ticks = int(rest[11]) + int(rest[12])  # utime + stime
            rss = int(read(root / f"proc/{pid}/statm").split()[1]) * page
        except (IndexError, ValueError):
            continue
        if rss <= 0:
            continue
        name = _PROGRAM_NAME.sub("?", stat[start + 1 : end])[:40] or "?"
        out[pid] = (name, ticks, rss)
    return out


def now(
    root: Path,
    sleep: Callable[[float], None] = time.sleep,
    clock_ticks: int | None = None,
    seconds: float = SAMPLE_SECONDS,
) -> dict:
    """How loaded the computer is at this moment and which programs cause it.

    Looks twice, ``seconds`` apart, so the processor figure is a real
    measurement. Programs are grouped by their short name. ``attention`` is the
    one of hardware_health plus ``cpu_busy``; a value that cannot be read is
    left out, never shown as 0.
    """
    if clock_ticks is None:
        try:
            clock_ticks = os.sysconf("SC_CLK_TCK")
        except (ValueError, OSError):
            clock_ticks = 100
    cpu0, procs0 = _cpu_times(root), _processes(root)
    sleep(seconds)
    cpu1, procs1 = _cpu_times(root), _processes(root)

    out: dict = {"sampled_seconds": seconds}
    attention = health(root)["attention"]
    if cpu0 and cpu1 and cpu1[1] > cpu0[1]:
        busy = round(100 * (cpu1[0] - cpu0[0]) / (cpu1[1] - cpu0[1]))
        out["cpu_percent"] = max(0, min(100, busy))
        if out["cpu_percent"] >= BUSY_CPU_PERCENT:
            attention.append({"kind": "cpu_busy", "percent": out["cpu_percent"]})
    out["memory"] = memory_state(root)

    cpu_by_name: dict[str, float] = {}
    mem_by_name: dict[str, int] = {}
    cores = os.cpu_count() or 1
    for pid, (name, ticks1, rss) in procs1.items():
        mem_by_name[name] = mem_by_name.get(name, 0) + rss
        before = procs0.get(pid)
        if before and before[0] == name and seconds > 0:
            used = max(ticks1 - before[1], 0) / clock_ticks / seconds
            cpu_by_name[name] = cpu_by_name.get(name, 0.0) + used
    out["top_by_cpu"] = [
        {"program": n, "cpu_percent_of_one_core": round(100 * v)}
        for n, v in sorted(cpu_by_name.items(), key=lambda kv: -kv[1])[:TOP_PROGRAMS]
        if round(100 * v) > 0
    ]
    out["top_by_memory"] = [
        {"program": n, "memory_gib": round(v / GIB, 2)}
        for n, v in sorted(mem_by_name.items(), key=lambda kv: -kv[1])[:TOP_PROGRAMS]
    ]
    out["cores"] = cores
    out["attention"] = attention
    out["not_checked"] = "graphics card and NPU load, temperature, network and disk speed"
    return out


# systemd unit names: letters, digits and : _ . - @ \ then a known type.
_UNIT = re.compile(
    r"^[\w:.@\\-]{1,120}\.(service|socket|timer|mount|automount|path|swap|scope|slice)$"
)
MAX_FAILED = 20
SYSTEMCTL = "/usr/bin/systemctl"


def _systemctl_failed(scope: str) -> str:
    """The text of ``systemctl --failed``: a fixed command, no shell, no arguments from outside."""
    argv = [SYSTEMCTL, "--failed", "--no-legend", "--plain", "--no-pager"]
    env = {"LANG": "C", "PATH": "/usr/bin"}
    if scope == "user":
        argv.insert(1, "--user")
        # The program runs with a clean environment; without this directory
        # systemctl --user cannot find the bus of the person's session.
        env["XDG_RUNTIME_DIR"] = f"/run/user/{os.getuid()}"
    done = subprocess.run(  # noqa: S603 - fixed argv
        argv,
        capture_output=True,
        text=True,
        timeout=5,
        check=False,
        env=env,
        stdin=subprocess.DEVNULL,
    )
    if done.returncode != 0:
        raise OSError(f"systemctl exited with {done.returncode}")
    return done.stdout


def services(run: Callable[[str], str] = _systemctl_failed) -> dict:
    """The units that failed, by name only.

    Never the messages of the journal or the command lines: those hold other
    people's text and file names. A scope that cannot be asked (no systemd
    user session, no ``systemctl``) is listed under ``not_checked``.
    """
    failed: list[dict] = []
    not_checked: list[str] = []
    for scope in ("system", "user"):
        try:
            text = run(scope)
        except (OSError, subprocess.SubprocessError):
            not_checked.append(scope)
            continue
        for line in text.splitlines():
            fields = line.replace("●", " ").replace("*", " ").split()
            if fields and _UNIT.match(fields[0]):
                failed.append({"unit": fields[0], "scope": scope})
    shown = failed[:MAX_FAILED]
    out: dict = {"failed": shown, "count": len(failed)}
    if len(failed) > len(shown):
        out["truncated"] = True
    if not_checked:
        out["not_checked"] = not_checked
    return out


DOCTOR = "/usr/bin/vilna-doctor"
MAX_DOCTOR_BYTES = 64 * 1024


def _run_doctor() -> str:
    """The JSON of ``vilna-doctor --json``: a fixed command, no shell, no arguments from outside."""
    done = subprocess.run(  # noqa: S603 - fixed argv
        [DOCTOR, "--json"],
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
        env={"LANG": "C", "PATH": "/usr/bin"},
        stdin=subprocess.DEVNULL,
    )
    if done.returncode != 0:
        raise OSError(f"vilna-doctor exited with {done.returncode}")
    return done.stdout


def doctor(run: Callable[[], str] = _run_doctor) -> dict:
    """The one-page report of vilna-doctor: failed services, error counts per service,
    space, memory. It never holds journal messages (the program itself leaves them out).

    A missing or failing ``vilna-doctor`` is said in the answer, not guessed.
    """
    try:
        text = run()
    except (OSError, subprocess.SubprocessError):
        return {"available": False, "note": "vilna-doctor is not installed or did not run"}
    if len(text) > MAX_DOCTOR_BYTES:
        return {"available": False, "note": "vilna-doctor gave an answer that is too long"}
    try:
        report = json.loads(text)
    except ValueError:
        return {"available": False, "note": "vilna-doctor gave an answer that is not JSON"}
    if not isinstance(report, dict):
        return {"available": False, "note": "vilna-doctor gave an answer that is not a report"}
    return {"available": True, "report": report}
