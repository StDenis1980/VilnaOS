#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Tests for obs/packages/vilna-hw-report/vilna-hw-report.

Each test builds a small fake computer (``sys``, ``proc``, ``etc``, ``usr``)
in a temporary folder and reads it with ``--root``. The machine is made up:
the device ids are real ids of common parts, the serial numbers and the MAC
address are invented and must never reach the report.

Run: python3 tools/test_hw_report.py
"""

from __future__ import annotations

import importlib.machinery
import importlib.util
import io
import json
import os
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest import mock

sys.dont_write_bytecode = True
ROOT = Path(__file__).resolve().parent.parent
PROGRAM = ROOT / "obs" / "packages" / "vilna-hw-report" / "vilna-hw-report"

_loader = importlib.machinery.SourceFileLoader("vilna_hw_report", str(PROGRAM))
_spec = importlib.util.spec_from_loader(_loader.name, _loader)
assert _spec is not None
hw = importlib.util.module_from_spec(_spec)
sys.modules[_loader.name] = hw  # dataclasses look the module up
_loader.exec_module(hw)

SERIAL = "SN-FAKE-0042-XYZ"
MAC = "02:00:5e:10:00:01"

FPRINT_HWDB = """\
# This file has been generated using fprint-list-udev-hwdb with all drivers enabled
# Supported by libfprint driver synaptics
usb:v06CBp00BD*
 ID_AUTOSUSPEND=1
 ID_PERSIST=0

# Known unsupported devices
usb:v04F3p0C4B*
 ID_AUTOSUSPEND=1
"""

PCI_IDS = """\
# fake pci.ids
8086  Intel Corporation
\ta7a0  Raptor Lake-P [Iris Xe Graphics]
\t51f0  Raptor Lake PCH CNVi WiFi
\t51ca  Raptor Lake-P/U/H cAVS
1022  Advanced Micro Devices, Inc. [AMD]
\t17f0  Strix/Krackan/Strix Halo Neural Processing Unit
C 00  Unclassified device
"""


def write(path: Path, text: str | bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    if isinstance(text, bytes):
        path.write_bytes(text)
    else:
        path.write_text(text, encoding="utf-8")


def pci(root: Path, slot: str, vendor: str, device: str, cls: str, driver: str = "") -> None:
    dev = root / "sys/devices/pci0000:00" / slot
    for name, value in (("vendor", vendor), ("device", device), ("class", cls)):
        write(dev / name, value + "\n")
    if driver:
        drv = root / "sys/bus/pci/drivers" / driver
        drv.mkdir(parents=True, exist_ok=True)
        os.symlink(drv, dev / "driver")
    link = root / "sys/bus/pci/devices" / slot
    link.parent.mkdir(parents=True, exist_ok=True)
    os.symlink(dev, link)


def usb(root: Path, port: str, vendor: str, product: str, name: str) -> None:
    dev = root / "sys/bus/usb/devices" / port
    write(dev / "idVendor", vendor + "\n")
    write(dev / "idProduct", product + "\n")
    write(dev / "product", name + "\n")
    write(dev / "serial", SERIAL + "\n")


def laptop(root: Path, fingerprint: tuple[str, str] = ("06cb", "00bd"), secure_boot: int = 1) -> None:
    write(root / "etc/os-release", 'NAME="Vilna"\nPRETTY_NAME="Vilna 0.4 Blavet (pre-alpha)"\n')
    write(root / "proc/sys/kernel/osrelease", "6.17.1-1-default\n")
    write(
        root / "proc/cpuinfo",
        "processor\t: 0\nmodel name\t: Intel(R) Core(TM) i5-1340P\nprocessor\t: 1\nmodel name\t: Intel(R) Core(TM) i5-1340P\n",
    )
    write(root / "proc/meminfo", "MemTotal:       16044000 kB\nMemFree: 1 kB\n")
    dmi = root / "sys/class/dmi/id"
    write(dmi / "sys_vendor", "Example Laptops\n")
    write(dmi / "product_name", "Book 3\n")
    write(dmi / "product_serial", SERIAL + "\n")
    write(dmi / "board_serial", SERIAL + "\n")
    write(dmi / "product_uuid", "11111111-2222-3333-4444-555555555555\n")
    write(dmi / "bios_vendor", "American Megatrends\n")
    write(dmi / "bios_version", "P05\n")
    efivar = root / "sys/firmware/efi/efivars" / hw.EFI_SECURE_BOOT
    write(efivar, bytes([6, 0, 0, 0, secure_boot]))
    write(root / "sys/class/tpm/tpm0/tpm_version_major", "2\n")
    pci(root, "0000:00:02.0", "0x8086", "0xa7a0", "0x030000", "i915")
    pci(root, "0000:00:14.3", "0x8086", "0x51f0", "0x028000", "iwlwifi")
    pci(root, "0000:00:1f.3", "0x8086", "0x51ca", "0x040380", "sof-audio-pci-intel-tgl")
    pci(root, "0000:00:00.0", "0x8086", "0xa706", "0x060000")  # host bridge, no driver: normal
    pci(root, "0000:c5:00.1", "0x1022", "0x17f0", "0x118000")  # NPU, no driver
    iface = root / "sys/class/net/wlp0s20f3"
    write(iface / "address", MAC + "\n")
    (iface / "wireless").mkdir(parents=True)
    os.symlink(root / "sys/devices/pci0000:00/0000:00:14.3", iface / "device")
    write(
        root / "proc/asound/cards",
        " 0 [sofhdadsp      ]: sof-hda-dsp - sof-hda-dsp\n                      Example-Book3\n",
    )
    usb(root, "3-9", fingerprint[0], fingerprint[1], "Prometheus MIS Touch Fingerprint Reader")
    usb(root, "3-5", "05c8", "0b04", "HD User Facing")
    # The camera's kernel driver is bound to the USB interface behind the video node.
    iface_dev = root / "sys/bus/usb/devices/3-5:1.0"
    drv = root / "sys/bus/usb/drivers/uvcvideo"
    drv.mkdir(parents=True)
    iface_dev.mkdir(parents=True)
    os.symlink(drv, iface_dev / "driver")
    write(root / "sys/class/video4linux/video0/name", "HD User Facing: HD User Facing\n")
    os.symlink(iface_dev, root / "sys/class/video4linux/video0/device")
    write(root / "usr/lib/udev/hwdb.d/60-autosuspend-fingerprint-reader.hwdb", FPRINT_HWDB)
    write(root / "usr/share/hwdata/pci.ids", PCI_IDS)


def run(root: Path, *args: str, names: list[str] | None = None) -> str:
    out = io.StringIO()
    with mock.patch.object(hw, "personal_names", return_value=names or []), redirect_stdout(out):
        code = hw.main(["--root", str(root), *args])
    assert code == 0
    return out.getvalue()


class HwReportTest(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_report_names_the_parts_testers_ask_about(self) -> None:
        laptop(self.root)
        text = run(self.root)
        self.assertIn("i5-1340P, 2 threads", text)
        self.assertIn("Iris Xe", text)
        self.assertIn("driver i915", text)
        self.assertIn("driver iwlwifi", text)
        self.assertIn("TPM 2.0", text)
        self.assertIn("Secure Boot: on", text)
        self.assertIn("sof-hda-dsp", text)

    def test_serials_mac_and_uuid_never_reach_the_report(self) -> None:
        laptop(self.root)
        for args in ((), ("--json",)):
            text = run(self.root, *args)
            self.assertNotIn(SERIAL, text)
            self.assertNotIn(MAC, text)
            self.assertNotIn("11111111-2222", text)
            self.assertNotIn("wlp0s20f3", text)

    def test_computer_and_user_names_are_replaced(self) -> None:
        laptop(self.root)
        # A person who called the computer after the laptop model.
        text = run(self.root, names=["Book", "denys"])
        self.assertNotIn("Book", text)
        self.assertIn("Example Laptops …", text)

    def test_npu_without_driver_is_shown_and_bridges_are_not(self) -> None:
        laptop(self.root)
        text = run(self.root)
        self.assertIn(
            "NPU: Advanced Micro Devices, Inc. [AMD] Strix/Krackan/Strix Halo Neural Processing Unit (1022:17f0, no driver)",
            text,
        )
        no_driver = text.split("PCI devices without a driver:")[1]
        self.assertIn("1022:17f0", no_driver)
        self.assertNotIn("8086:a706", no_driver)

    def test_fingerprint_sensor_support_comes_from_libfprint(self) -> None:
        laptop(self.root)
        self.assertIn("06cb:00bd, driver synaptics, supported by libfprint", run(self.root))

    def test_unsupported_fingerprint_sensor_is_said_so(self) -> None:
        laptop(self.root, fingerprint=("04f3", "0c4b"))
        self.assertIn("listed as unsupported by the main libfprint", run(self.root))

    def test_usb_camera_shows_its_kernel_driver_and_sensor_is_not_called_driverless(self) -> None:
        laptop(self.root)
        text = run(self.root)
        camera = next(line for line in text.splitlines() if line.startswith("Camera:"))
        self.assertIn("driver uvcvideo", camera)
        sensor = next(line for line in text.splitlines() if line.startswith("Fingerprint sensor:"))
        self.assertNotIn("no driver", sensor)

    def test_card_reader_in_the_unsupported_list_is_not_a_fingerprint_sensor(self) -> None:
        laptop(self.root)
        usb(self.root, "3-7", "0bda", "0129", "USB2.0-CRW")
        write(
            self.root / "usr/lib/udev/hwdb.d/60-autosuspend-fingerprint-reader.hwdb",
            FPRINT_HWDB + "usb:v0BDAp0129*\n ID_AUTOSUSPEND=1\n",
        )
        self.assertNotIn("USB2.0-CRW", run(self.root))

    def test_secure_boot_off(self) -> None:
        laptop(self.root, secure_boot=0)
        self.assertIn("Secure Boot: off", run(self.root))

    def test_empty_machine_does_not_crash(self) -> None:
        text = run(self.root)
        self.assertIn("TPM: none found", text)
        self.assertIn("Every PCI device has a driver.", text)
        data = json.loads(run(self.root, "--json"))
        self.assertEqual(data["devices"], [])

    def test_scrub_ignores_short_names(self) -> None:
        self.assertEqual(hw.scrub("PCI ab", ["ab"]), "PCI ab")


if __name__ == "__main__":
    unittest.main()
