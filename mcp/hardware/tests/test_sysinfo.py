# SPDX-License-Identifier: Apache-2.0
import json
import re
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


class _Stat:
    def __init__(self, total_gib: float, free_gib: float):
        self.f_frsize = 4096
        self.f_blocks = int(total_gib * 1024**3 / 4096)
        self.f_bavail = int(free_gib * 1024**3 / 4096)


def _health_root(tmp_path: Path, *, avail_kb: int, battery_full: int) -> Path:
    put(tmp_path, "proc/meminfo", f"MemTotal: 16777216 kB\nMemAvailable: {avail_kb} kB\n"
        "SwapTotal: 4194304 kB\nSwapFree: 4194304 kB\n")  # fmt: skip
    put(tmp_path, "proc/mounts", "/dev/nvme0n1p2 / btrfs rw 0 0\ntmpfs /run tmpfs rw 0 0\n"
        "/dev/nvme0n1p2 /home btrfs rw 0 0\n")  # fmt: skip
    put(tmp_path, "proc/uptime", "7200.5 100.0\n")
    put(tmp_path, "sys/class/power_supply/BAT0/status", "Discharging\n")
    put(tmp_path, "sys/class/power_supply/BAT0/capacity", "80\n")
    put(tmp_path, "sys/class/power_supply/BAT0/energy_full", f"{battery_full}\n")
    put(tmp_path, "sys/class/power_supply/BAT0/energy_full_design", "50000000\n")
    return tmp_path


def test_a_healthy_computer_has_nothing_that_needs_attention(tmp_path: Path):
    root = _health_root(tmp_path, avail_kb=8_000_000, battery_full=45_000_000)
    out = sysinfo.health(root, lambda mount: _Stat(500, 300))
    assert out["attention"] == []
    assert [d["mount"] for d in out["disks"]] == ["/"]  # one device once, tmpfs never
    assert out["uptime_hours"] == 2.0
    assert out["batteries"][0]["health_percent"] == 90


def test_a_full_disk_low_memory_and_a_worn_battery_are_named(tmp_path: Path):
    root = _health_root(tmp_path, avail_kb=500_000, battery_full=20_000_000)
    out = sysinfo.health(root, lambda mount: _Stat(500, 3))
    kinds = {a["kind"] for a in out["attention"]}
    assert {"disk_almost_full", "memory_low", "battery_worn"} <= kinds


def test_a_disk_that_cannot_be_read_is_left_out_not_an_error(tmp_path: Path):
    root = _health_root(tmp_path, avail_kb=8_000_000, battery_full=45_000_000)

    def broken(mount: str):
        raise OSError("no")

    assert sysinfo.health(root, broken)["disks"] == []


# -- services that failed -------------------------------------------------------

SYSTEM_FAILED = """\
\u25cf cups.service           loaded failed failed CUPS Scheduler
\u25cf backup.timer           loaded failed failed Backup
  not a unit line here
\u25cf evil;rm -rf.service    loaded failed failed bad name
"""


def test_failed_services_are_names_only_and_odd_lines_are_dropped():
    def run(scope):
        return SYSTEM_FAILED if scope == "system" else ""

    out = sysinfo.services(run)
    assert [(f["unit"], f["scope"]) for f in out["failed"]] == [
        ("cups.service", "system"),
        ("backup.timer", "system"),
    ]
    assert "CUPS" not in json.dumps(out) and out["count"] == 2


def test_a_scope_that_cannot_be_asked_is_said_not_hidden():
    def run(scope):
        if scope == "user":
            raise OSError("no user session")
        return ""

    out = sysinfo.services(run)
    assert out["failed"] == [] and out["not_checked"] == ["user"]


def test_a_long_list_is_cut_and_says_so():
    many = "\n".join(f"u{n}.service loaded failed failed x" for n in range(50))
    out = sysinfo.services(lambda scope: many if scope == "system" else "")
    assert len(out["failed"]) < out["count"] and out["truncated"] is True


def test_the_user_scope_gets_the_runtime_dir_and_the_system_scope_does_not(monkeypatch):
    seen = {}

    def fake_run(argv, **kw):
        seen["--user" in argv] = kw["env"]
        return type("Done", (), {"returncode": 0, "stdout": ""})()

    monkeypatch.setattr(sysinfo.subprocess, "run", fake_run)
    sysinfo._systemctl_failed("system")
    sysinfo._systemctl_failed("user")
    assert "XDG_RUNTIME_DIR" in seen[True] and "XDG_RUNTIME_DIR" not in seen[False]


def _proc(root: Path, pid: int, comm: str, ticks: int, pages: int) -> None:
    # fields after "(comm)": state, 10 more, then utime and stime (14th and 15th overall)
    put(root, f"proc/{pid}/stat", f"{pid} ({comm}) S 1 1 1 0 -1 0 0 0 0 0 {ticks} 0 0 0\n")
    put(root, f"proc/{pid}/statm", f"100 {pages} 10 1 0 0 0\n")


def _now_root(tmp_path: Path) -> Path:
    put(tmp_path, "proc/stat", "cpu  100 0 100 800 0 0 0 0\n")
    put(tmp_path, "proc/meminfo", "MemTotal: 16777216 kB\nMemAvailable: 8388608 kB\n")
    _proc(tmp_path, 11, "firefox", 0, 262144)  # 1 GiB at 4 KiB pages
    _proc(tmp_path, 12, "my secret name!", 0, 1000)
    _proc(tmp_path, 13, "kworker", 0, 0)  # a kernel thread: no memory
    return tmp_path


def test_now_names_the_programs_that_load_the_computer(tmp_path: Path):
    root = _now_root(tmp_path)

    def later(_seconds: float) -> None:
        put(root, "proc/stat", "cpu  150 0 150 900 0 0 0 0\n")  # 50% busy
        _proc(root, 11, "firefox", 100, 262144)  # 100 ticks in 0.5 s = 2 cores at 100 Hz
        _proc(root, 12, "my secret name!", 1, 1000)
        _proc(root, 13, "kworker", 500, 0)

    out = sysinfo.now(root, sleep=later, clock_ticks=100, seconds=0.5)
    assert out["cpu_percent"] == 50
    assert out["top_by_cpu"][0]["program"] == "firefox"
    cpu = [r["cpu_percent_of_one_core"] for r in out["top_by_cpu"]]
    assert cpu == sorted(cpu, reverse=True) and cpu[0] > 100
    assert out["top_by_memory"][0] == {"program": "firefox", "memory_gib": 1.0}
    names = {r["program"] for r in out["top_by_cpu"] + out["top_by_memory"]}
    assert "kworker" not in names
    assert all(re.fullmatch(r"[\w.+@:?-]+", n) for n in names)  # odd characters are replaced
    assert out["attention"] == []


def test_now_says_cpu_busy_and_reuses_the_health_attention(tmp_path: Path):
    root = _now_root(tmp_path)
    put(root, "proc/meminfo", "MemTotal: 16777216 kB\nMemAvailable: 100000 kB\n")

    def later(_seconds: float) -> None:
        put(root, "proc/stat", "cpu  1000 0 100 810 0 0 0 0\n")

    kinds = {a["kind"] for a in sysinfo.now(root, sleep=later, clock_ticks=100)["attention"]}
    assert {"cpu_busy", "memory_low"} <= kinds


def test_now_leaves_out_what_it_cannot_read_instead_of_showing_zero(tmp_path: Path):
    out = sysinfo.now(tmp_path, sleep=lambda _s: None)
    assert "cpu_percent" not in out
    assert out["top_by_cpu"] == [] and out["top_by_memory"] == []


def test_doctor_passes_the_report_and_says_when_it_cannot():
    ok = sysinfo.doctor(lambda: '{"failed_units": []}')
    assert ok == {"available": True, "report": {"failed_units": []}}

    def missing() -> str:
        raise FileNotFoundError("vilna-doctor")

    for run in (missing, lambda: "not json", lambda: "[1]", lambda: "x" * (1 << 20)):
        out = sysinfo.doctor(run)
        assert out["available"] is False and "report" not in out
