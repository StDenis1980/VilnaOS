# SPDX-License-Identifier: Apache-2.0
from pathlib import Path

import pytest

from vilna_mcp_hardware import sysinfo


def put(root: Path, rel: str, text: str) -> None:
    path = root / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


@pytest.fixture
def root(tmp_path: Path) -> Path:
    put(tmp_path, "etc/os-release", 'NAME="Vilna"\nPRETTY_NAME="Vilna OS 0.2"\n')
    put(tmp_path, "proc/sys/kernel/osrelease", "6.18.1\n")
    put(
        tmp_path,
        "proc/cpuinfo",
        "processor : 0\nmodel name : Test CPU\n\nprocessor : 1\nmodel name : Test CPU\n",
    )
    put(tmp_path, "proc/meminfo", "MemTotal:       16777216 kB\n")
    put(tmp_path, "sys/class/dmi/id/sys_vendor", "Acme\n")
    put(tmp_path, "sys/class/dmi/id/product_name", "Laptop 1\n")
    put(tmp_path, "sys/class/dmi/id/product_serial", "SERIAL-12345\n")
    put(tmp_path, "sys/class/dmi/id/board_serial", "BOARD-98765\n")
    # A Wi-Fi adapter and a cable adapter, and the loopback and a VPN with no device behind them.
    wifi = tmp_path / "sys/class/net/wlan0"
    put(tmp_path, "sys/class/net/wlan0/operstate", "up\n")
    put(tmp_path, "sys/class/net/wlan0/address", "aa:bb:cc:dd:ee:ff\n")
    put(tmp_path, "sys/class/net/wlan0/wireless/status", "0\n")
    put(tmp_path, "sys/class/net/wlan0/device/vendor", "0x8086\n")
    put(tmp_path, "sys/class/net/wlan0/device/device", "0x2725\n")
    put(tmp_path, "sys/class/net/eth0/operstate", "up\n")
    put(tmp_path, "sys/class/net/eth0/speed", "1000\n")
    put(tmp_path, "sys/class/net/eth0/duplex", "full\n")
    put(tmp_path, "sys/class/net/eth0/device/vendor", "0x10ec\n")
    put(tmp_path, "sys/class/net/eth0/device/device", "0x8168\n")
    put(tmp_path, "sys/class/net/lo/operstate", "unknown\n")
    put(tmp_path, "sys/class/net/wg0/operstate", "unknown\n")
    assert wifi.exists()
    put(
        tmp_path,
        "proc/net/wireless",
        "Inter-| sta-|   Quality        |   Discarded packets\n"
        " face | tus | link level noise |  nwid\n"
        " wlan0: 0000   62.  -48.  -256        0\n",
    )
    put(
        tmp_path,
        "usr/share/hwdata/pci.ids",
        "# list\n8086  Intel Corporation\n\t2725  Wi-Fi 6E AX210\n"
        "10ec  Realtek\n\t8168  RTL8111 Gigabit\n",
    )
    return tmp_path


def test_the_computer_is_described_without_serial_numbers(root: Path):
    info = sysinfo.hardware(root)
    assert info["system"] == "Vilna OS 0.2"
    assert info["model"] == "Acme Laptop 1"
    assert info["cpu"] == "Test CPU" and info["cpu_threads"] == 2
    assert info["memory_gib"] == 16.0
    text = str(info)
    assert "SERIAL" not in text and "BOARD-" not in text and "aa:bb" not in text


def test_adapters_show_kind_state_speed_and_signal(root: Path):
    rows = {r["interface"]: r for r in sysinfo.network_interfaces(root)}
    assert set(rows) == {"wlan0", "eth0"}  # no loopback, no VPN
    assert rows["eth0"]["kind"] == "ethernet" and rows["eth0"]["link_speed_mbit"] == 1000
    assert rows["eth0"]["duplex"] == "full"
    assert rows["wlan0"]["kind"] == "wifi" and rows["wlan0"]["signal_dbm"] == -48
    assert rows["wlan0"]["link_quality"] == 62
    assert "link_speed_mbit" not in rows["wlan0"]


def test_adapter_names_come_from_the_pci_list(root: Path):
    rows = {r["interface"]: r for r in sysinfo.network_interfaces(root)}
    assert "AX210" in rows["wlan0"]["name"] and "Intel" in rows["wlan0"]["name"]
    assert "RTL8111" in rows["eth0"]["name"]


def test_a_missing_speed_or_negative_speed_is_left_out(root: Path):
    put(root, "sys/class/net/eth0/speed", "-1\n")
    row = next(r for r in sysinfo.network_interfaces(root) if r["interface"] == "eth0")
    assert "link_speed_mbit" not in row


def test_an_empty_root_gives_empty_answers_not_errors(tmp_path: Path):
    info = sysinfo.hardware(tmp_path)
    assert info["devices"] == [] and info["network_adapters"] == []
    assert sysinfo.network(tmp_path)["adapters"] == []


def test_the_answer_says_drivers_come_with_the_system(root: Path):
    assert "system updates" in sysinfo.network(root)["drivers_note"]
    assert "not measured" in sysinfo.network(root)["internet_speed"]


def test_a_garbage_file_does_not_stop_the_report(root: Path):
    put(root, "proc/meminfo", "MemTotal: lots\n")
    put(root, "proc/net/wireless", "\x00\x01 garbage\n")
    assert sysinfo.hardware(root)["memory_gib"] == 0.0
