# SPDX-License-Identifier: GPL-3.0-or-later
"""A program's own keyboard or mouse is found, real hardware is not (docs/adr/0029)."""

from sandro import virtual_input

REAL = """I: Bus=0011 Vendor=0001 Product=0001 Version=ab41
N: Name="AT Translated Set 2 keyboard"
P: Phys=isa0060/serio0/input0
S: Sysfs=/devices/platform/i8042/serio0/input/input3
H: Handlers=sysrq kbd event3 leds

I: Bus=0003 Vendor=046d Product=c52b Version=0111
N: Name="USB Receiver Mouse"
P: Phys=usb-0000:00:14.0-2/input0
S: Sysfs=/devices/pci0000:00/0000:00:14.0/usb1/1-2/1-2:1.0/input/input7
H: Handlers=mouse0 event7
"""

MADE = """I: Bus=0003 Vendor=0000 Product=0000 Version=0000
N: Name="virtual keyboard"
P: Phys=
S: Sysfs=/devices/virtual/input/input23
H: Handlers=sysrq kbd event9

I: Bus=0003 Vendor=0000 Product=0000 Version=0000
N: Name="virtual pointer"
P: Phys=
S: Sysfs=/devices/virtual/input/input24
H: Handlers=mouse1 event10

I: Bus=0019 Vendor=0000 Product=0001 Version=0000
N: Name="Power Button"
P: Phys=LNXPWRBN/button/input0
S: Sysfs=/devices/LNXSYSTM:00/LNXPWRBN:00/input/input1
H: Handlers=kbd event1
"""


def test_real_hardware_is_not_virtual():
    assert virtual_input.parse(REAL) == []


def test_devices_made_by_a_program_are_found():
    assert virtual_input.parse(REAL + "\n" + MADE) == ["virtual keyboard", "virtual pointer"]


def test_a_virtual_device_that_neither_types_nor_points_is_ignored():
    sensor = 'N: Name="sensor"\nS: Sysfs=/devices/virtual/input/input30\nH: Handlers=event30\n'
    assert virtual_input.parse(sensor) == []


def test_an_unreadable_list_means_none(tmp_path):
    assert virtual_input.devices(tmp_path / "missing") == []
    (tmp_path / "list").write_bytes(b"\xff\xfe" + MADE.encode())
    assert virtual_input.devices(tmp_path / "list") == ["virtual keyboard", "virtual pointer"]
