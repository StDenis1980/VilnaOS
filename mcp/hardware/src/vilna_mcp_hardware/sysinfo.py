# SPDX-License-Identifier: Apache-2.0
"""What the kernel says about this computer, read from /sys and /proc.

Everything is read from files under ``root`` (``/`` on a real computer, a
folder of fake files in the tests). Nothing is run, nothing goes on the
network. Serial numbers, MAC addresses, IP addresses, network names, the
computer name and the user name are never read, so they cannot be shown.
"""

from __future__ import annotations

import re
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
