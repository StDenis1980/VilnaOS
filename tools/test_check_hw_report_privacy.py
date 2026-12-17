#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Tests of tools/check_hw_report_privacy.py (wave 11, D179).

The good reports are written by the real vilna-hw-report (obs/packages/vilna-hw-report)
from a made-up computer under a temporary folder, so the checker sees exactly the format
the program writes. Every serial number, MAC address, UUID, host name, user name, SSID
and address in these tests is invented. Nothing uses the network or root.

Run: python3 tools/test_check_hw_report_privacy.py
"""

from __future__ import annotations

import base64
import contextlib
import importlib.machinery
import importlib.util
import io
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import check_hw_report_privacy as chk  # noqa: E402

PROGRAM = HERE.parent / "obs" / "packages" / "vilna-hw-report" / "vilna-hw-report"
_loader = importlib.machinery.SourceFileLoader("vilna_hw_report_for_privacy", str(PROGRAM))
_spec = importlib.util.spec_from_loader(_loader.name, _loader)
assert _spec is not None
hw = importlib.util.module_from_spec(_spec)
sys.modules[_loader.name] = hw
_loader.exec_module(hw)

# Invented identifiers.
SERIAL = "SN-FAKE-0042-XYZ"
MAC = "02:00:5e:10:00:01"
UUID = "123e4567-e89b-42d3-a456-426614174000"
HOST = "vygadanyi-laptop"
USER = "oksana"
DOC_IP = "192.0.2.55"
DOC_IP6 = "2001:db8::55"
HOME = "/" + "home/" + USER + "/report.json"
LANGS = (
    "uk", "en", "es", "pl", "de", "fr", "it", "ro",
    "cs", "lt", "ca", "ca@valencia", "gl", "eu", "pt",
)  # fmt: skip
ON = {"VILNA_HW_REPORT_PRIVACY": "1"}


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


def fake_laptop(root: Path) -> None:
    """A made-up laptop with invented serial numbers and a MAC address in its files."""
    write(root / "etc/os-release", 'NAME="Vilna"\nPRETTY_NAME="Vilna 0.4 Blavet (pre-alpha)"\n')
    write(root / "proc/sys/kernel/osrelease", "6.17.1-1-default\n")
    write(
        root / "proc/cpuinfo",
        "processor\t: 0\nmodel name\t: Intel(R) Core(TM) i5-1340P\n"
        "processor\t: 1\nmodel name\t: Intel(R) Core(TM) i5-1340P\n",
    )
    write(root / "proc/meminfo", "MemTotal:       16044000 kB\n")
    dmi = root / "sys/class/dmi/id"
    write(dmi / "sys_vendor", "Example Laptops\n")
    write(dmi / "product_name", "Book 3\n")
    write(dmi / "product_serial", SERIAL + "\n")
    write(dmi / "board_serial", SERIAL + "\n")
    write(dmi / "product_uuid", UUID + "\n")
    write(dmi / "bios_vendor", "American Megatrends\n")
    write(dmi / "bios_version", "P05\n")
    write(root / "sys/firmware/efi/efivars" / hw.EFI_SECURE_BOOT, bytes([6, 0, 0, 0, 1]))
    write(root / "sys/class/tpm/tpm0/tpm_version_major", "2\n")
    pci(root, "0000:00:02.0", "0x8086", "0xa7a0", "0x030000", "i915")
    pci(root, "0000:00:14.3", "0x8086", "0x51f0", "0x028000", "iwlwifi")
    pci(root, "0000:00:1f.3", "0x8086", "0x51ca", "0x040380", "sof-audio-pci-intel-tgl")
    pci(root, "0000:c5:00.1", "0x1022", "0x17f0", "0x118000")
    iface = root / "sys/class/net/wlp0s20f3"
    write(iface / "address", MAC + "\n")
    (iface / "wireless").mkdir(parents=True)
    wifi = root / "sys/devices/pci0000:00/0000:00:14.3"
    (iface / "device").symlink_to(wifi)
    usb = root / "sys/bus/usb/devices/1-3"
    write(usb / "idVendor", "06cb\n")
    write(usb / "idProduct", "00bd\n")
    write(usb / "product", "Synaptics FP\n")
    write(usb / "serial", SERIAL + "\n")
    write(
        root / "usr/share/hwdata/pci.ids",
        "8086  Intel Corporation\n\ta7a0  Raptor Lake-P [Iris Xe Graphics]\n"
        "\t51f0  Raptor Lake PCH CNVi WiFi\n\t51ca  Raptor Lake-P/U/H cAVS\n"
        "1022  Advanced Micro Devices, Inc. [AMD]\n"
        "\t17f0  Strix/Krackan/Strix Halo Neural Processing Unit\nC 00  Unclassified\n",
    )
    write(root / "usr/share/hwdata/usb.ids", "06cb  Synaptics, Inc.\n\t00bd  Prometheus\n")
    write(
        root / "usr/lib/udev/hwdb.d/60-autosuspend-fingerprint-reader.hwdb",
        "# Supported by libfprint driver synaptics\nusb:v06CBp00BD*\n ID_AUTOSUSPEND=1\n",
    )
    write(root / "proc/asound/cards", " 0 [dsp            ]: sof-hda-dsp - sof-hda-dsp\n")


def real_report(root: Path) -> dict:
    report = hw.build(root)
    from dataclasses import asdict

    return json.loads(json.dumps(asdict(report)))


class Base(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls._tmp = tempfile.TemporaryDirectory()
        root = Path(cls._tmp.name) / "machine"
        fake_laptop(root)
        cls.good = real_report(root)

    @classmethod
    def tearDownClass(cls) -> None:
        cls._tmp.cleanup()

    def setUp(self) -> None:
        self._dir = tempfile.TemporaryDirectory()
        self.dir = Path(self._dir.name)

    def tearDown(self) -> None:
        self._dir.cleanup()

    def report(self, **changes: object) -> dict:
        data = json.loads(json.dumps(self.good))
        data.update(changes)
        return data

    def file(self, data: object, name: str = "r.json") -> str:
        p = self.dir / name
        p.write_bytes(data if isinstance(data, bytes) else json.dumps(data).encode("utf-8"))
        return str(p)

    def codes(self, data: object) -> list[str]:
        return [f.code for f in chk.check_report(data).findings.items]

    def run_cli(self, *args: str, env: dict | None = None, stdin: bytes | None = None):
        out, err = io.StringIO(), io.StringIO()
        old = sys.stdin
        if stdin is not None:
            sys.stdin = io.TextIOWrapper(io.BytesIO(stdin), encoding="utf-8")
        try:
            with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
                code = chk.main(list(args), ON if env is None else env)
        finally:
            sys.stdin = old
        return code, out.getvalue(), err.getvalue()


class RealFormat(Base):
    def test_report_of_the_real_program_is_clean(self) -> None:
        self.assertEqual(self.codes(self.good), [])

    def test_real_program_output_has_the_fields_of_the_allow_list(self) -> None:
        self.assertEqual(set(self.good), set(chk.TOP_FIELDS))
        for dev in self.good["devices"] + self.good["no_driver"]:
            self.assertEqual(set(dev), set(chk.DEVICE_FIELDS))

    def test_cli_clean_report_exit_0(self) -> None:
        code, out, err = self.run_cli(self.file(self.good))
        self.assertEqual(code, 0)
        self.assertIn("clean", out)
        self.assertEqual(err, "")

    def test_hardware_names_with_brackets_are_not_serials(self) -> None:
        for name in (
            "Intel(R) Core(TM) i7-1165G7 @ 2.80GHz, 8 threads",
            "Intel Corporation Raptor Lake-P [Iris Xe Graphics]",
            "Advanced Micro Devices, Inc. [AMD] Rembrandt [Radeon 680M]",
            "AMD Ryzen 7 5800U with Radeon Graphics, 16 threads",
            "UEFI, INSYDE Corp. 1.07",
            "NVIDIA Corporation GA107M [GeForce RTX 3050 Mobile]",
            "Vilna 0.4 Blavet (pre-alpha)",
        ):
            with self.subTest(name=name):
                self.assertEqual(self.codes(self.report(cpu=name)), [])

    def test_kernel_and_versions_are_not_addresses(self) -> None:
        self.assertEqual(self.codes(self.report(kernel="6.17.1-1-default")), [])
        self.assertEqual(self.codes(self.report(version="0.2.1")), [])

    def test_translated_secure_boot_is_a_warning_only(self) -> None:
        data = self.report(secure_boot="увімкнено")
        found = chk.check_report(data).findings.items
        self.assertEqual([(f.code, f.severity) for f in found], [("bad_value", "warning")])
        code, _, _ = self.run_cli(self.file(data))
        self.assertEqual(code, 0)
        code, _, _ = self.run_cli(self.file(data), "--strict")
        self.assertEqual(code, 1)

    def test_empty_devices_are_fine(self) -> None:
        self.assertEqual(self.codes(self.report(devices=[], no_driver=[])), [])


class AllowList(Base):
    def test_unknown_top_field_is_an_error(self) -> None:
        self.assertIn("unknown_field", self.codes(self.report(colour="blue")))

    def test_personal_fields_are_named(self) -> None:
        for key, kind in (
            ("product_serial", "a serial number"),
            ("hostname", "a host name"),
            ("mac_address", "a MAC address"),
            ("disk_uuid", "a UUID"),
            ("username", "a user name"),
            ("ssid", "an SSID"),
            ("ek_pub", "a TPM EK identifier"),
            ("ipv4", "an IP address"),
        ):
            with self.subTest(key=key):
                found = chk.check_report(self.report(**{key: "x"})).findings.items
                self.assertIn("personal_field", [f.code for f in found])
                self.assertIn(kind, [f.params.get("kind_name") for f in found])

    def test_unknown_device_field(self) -> None:
        data = self.report()
        data["devices"][0]["serial"] = SERIAL
        found = chk.check_report(data).findings.items
        self.assertEqual(found[0].path, "devices[0].serial")
        self.assertIn("personal_field", [f.code for f in found])

    def test_nested_personal_field_in_unknown_field(self) -> None:
        data = self.report(extra={"deep": [{"board_serial": SERIAL}]})
        codes = self.codes(data)
        self.assertIn("unknown_field", codes)
        self.assertIn("personal_field", codes)
        self.assertIn("serial", codes)

    def test_cyrillic_twin_key(self) -> None:
        data = self.report()
        del data["cpu"]
        data["\u0441pu"] = "Intel"
        found = chk.check_report(data).findings.items
        self.assertIn("lookalike_key", [f.code for f in found])

    def test_cyrillic_twin_of_personal_key(self) -> None:
        data = self.report(**{"\u0455erial": SERIAL})
        self.assertIn("personal_field", self.codes(data))

    def test_key_with_different_case_or_separator_is_a_twin(self) -> None:
        for key in ("CPU", "secure-boot", "memory gib"):
            with self.subTest(key=key):
                self.assertIn("lookalike_key", self.codes(self.report(**{key: "x"})))

    def test_hidden_character_in_key(self) -> None:
        self.assertIn("hidden_key", self.codes(self.report(**{"cpu\u200b": "x"})))

    def test_identifier_used_as_a_key_is_not_printed(self) -> None:
        data = self.report(**{MAC: "x", SERIAL: "y"})
        paths = [f.path for f in chk.check_report(data).findings.items]
        self.assertTrue(paths)
        for p in paths:
            self.assertNotIn(MAC, p)
            self.assertNotIn(SERIAL, p)
        code, out, err = self.run_cli(self.file(data), "--scrub")
        self.assertEqual(code, 1)
        self.assertNotIn(MAC, out + err)
        self.assertNotIn(SERIAL, out + err)

    def test_wrong_types(self) -> None:
        self.assertIn("bad_type", self.codes(self.report(cpu=5)))
        self.assertIn("bad_type", self.codes(self.report(devices={"a": 1})))
        self.assertIn("bad_type", self.codes(self.report(memory_gib="8")))
        self.assertIn("bad_type", self.codes(self.report(memory_gib=True)))
        data = self.report()
        data["devices"][0] = "text"
        self.assertIn("bad_type", self.codes(data))
        data = self.report()
        data["devices"][0]["name"] = ["x"]
        self.assertIn("bad_type", self.codes(data))

    def test_ids_must_be_vendor_device(self) -> None:
        for ids in ("8086:A7A0", "0x8086:0xa7a0", MAC, "../../etc", "8086-a7a0"):
            with self.subTest(ids=ids):
                data = self.report()
                data["devices"][1]["ids"] = ids
                self.assertIn("bad_ids", self.codes(data))

    def test_colon_ids_of_a_device_without_ids_is_accepted(self) -> None:
        data = self.report()
        data["devices"][0]["ids"] = ":"
        self.assertNotIn("bad_ids", self.codes(data))

    def test_unknown_device_kind_is_a_warning(self) -> None:
        data = self.report()
        data["devices"][0]["kind"] = "toaster"
        found = chk.check_report(data).findings.items
        self.assertEqual([(f.code, f.severity) for f in found], [("bad_kind", "warning")])

    def test_version_shape(self) -> None:
        self.assertIn("bad_value", self.codes(self.report(version="latest " + SERIAL)))
        self.assertIn("bad_value", self.codes(self.report(version="v1")))

    def test_memory_range(self) -> None:
        self.assertIn("bad_number", self.codes(self.report(memory_gib=-1)))
        self.assertIn("bad_number", self.codes(self.report(memory_gib=1e9)))


class Identifiers(Base):
    def bad(self, field: str, value: str, code: str) -> None:
        codes = self.codes(self.report(**{field: value}))
        self.assertIn(code, codes, (value, codes))

    def test_serial_in_brackets_in_model_name(self) -> None:
        self.bad("model", f"Example Book 3 ({SERIAL})", "serial")
        self.bad("model", "Example Book 3 [AB12CD34]", "serial")
        self.bad("model", "Example Book 3 (123456789)", "serial")
        self.bad("model", "Example Book 3 (serial)", "serial")

    def test_serial_labels(self) -> None:
        for text in ("Serial: 7XJK22", "S/N 123456", "SN: Q9W8E7", "service tag 8HJK2L1"):
            with self.subTest(text=text):
                self.bad("model", "Book " + text, "serial")

    def test_mac_forms(self) -> None:
        for text in (
            MAC,
            MAC.upper().replace(":", "-"),
            "0200.5e10.0001",
            "02.00.5e.10.00.01",
            "02 00 5e 10 00 01",
            "MAC 02005e100001",
        ):
            with self.subTest(text=text):
                self.bad("devices_name", "Adapter " + text, "mac")

    def codes_device_name(self, value: str) -> list[str]:
        data = self.report()
        data["devices"][0]["name"] = value
        return self.codes(data)

    def test_mac_in_device_name(self) -> None:
        self.assertIn("mac", self.codes_device_name("Wi-Fi " + MAC))

    def test_uuid(self) -> None:
        self.bad("model", "disk " + UUID, "uuid")
        self.bad("model", "UUID " + UUID.replace("-", ""), "uuid")
        self.bad("model", "PARTUUID=" + UUID.upper(), "uuid")

    def test_ip_addresses(self) -> None:
        self.bad("system", "Vilna at " + DOC_IP, "ip")
        self.bad("system", "Vilna at " + DOC_IP6, "ip")
        self.bad("system", "Vilna at 10.1.2.3", "ip")
        self.bad("system", "Vilna at fe80::1", "ip")

    def test_home_paths(self) -> None:
        self.bad("firmware", "log in " + HOME, "home")
        self.bad("firmware", "C:" + "\\Users\\" + USER + "\\x", "home")
        self.bad("firmware", "/Users/" + USER, "home")
        self.bad("firmware", "~/notes", "home")

    def test_host_names(self) -> None:
        self.bad("model", "hostname: " + HOST, "host")
        self.bad("model", HOST + ".local", "host")
        self.bad("model", "computer name " + HOST, "host")

    def test_user_names(self) -> None:
        self.bad("model", "user=" + USER, "user")
        self.bad("model", "owner: " + USER, "user")

    def test_ssid(self) -> None:
        self.bad("model", "SSID: VygadanaMerezha", "ssid")
        self.bad("model", "connected to ssid VygadanaMerezha", "ssid")

    def test_tpm_ek(self) -> None:
        self.bad("tpm", "TPM 2.0 EK certificate present", "ek")
        self.bad("tpm", "TPM 2.0, ekpub AAAA", "ek")
        self.bad("tpm", "TPM 2.0 endorsement key", "ek")

    def test_email_and_iban(self) -> None:
        self.bad("model", "mail " + USER + "@example.org", "email")
        iban = "DE89" + "3704" + "0044" + "0532" + "0130" + "00"
        self.bad("model", "x " + iban, "iban")

    def test_long_hex_or_base64_blob(self) -> None:
        self.bad("model", "x deadbeefdeadbeefdeadbeef", "blob")
        self.bad("model", "x 0123456789abcdef0123", "blob")

    def test_identifiers_in_every_string_field(self) -> None:
        for field in chk.TOP_STRINGS:
            if field == "version":
                continue
            with self.subTest(field=field):
                self.assertIn("mac", self.codes(self.report(**{field: "x " + MAC})))
        for field in chk.DEVICE_FIELDS:
            if field in ("ids", "kind"):
                continue
            data = self.report()
            data["no_driver"][0][field] = "x " + UUID
            self.assertIn("uuid", self.codes(data))


class Hidden(Base):
    """Identifiers split, disguised or encoded."""

    def codes_model(self, value: str) -> list[str]:
        return self.codes(self.report(model=value))

    def test_fullwidth_mac(self) -> None:
        full = "".join(chr(ord(c) + 0xFEE0) if c != ":" else "\uff1a" for c in MAC)
        self.assertIn("mac", self.codes_model(full))

    def test_arabic_digits_in_ip(self) -> None:
        text = "".join(chr(ord(c) + 0x0660 - 0x30) if c.isdigit() else c for c in DOC_IP)
        self.assertIn("ip", self.codes_model(text))

    def test_cyrillic_lookalike_label(self) -> None:
        codes = self.codes_model("Book (\u0455n: 123456)")
        self.assertIn("serial", codes)
        self.assertIn("lookalike_chars", codes)

    def test_zero_width_inside_mac(self) -> None:
        codes = self.codes_model("02:00\u200b:5e:10:00:01")
        self.assertIn("mac", codes)
        self.assertIn("hidden_chars", codes)

    def test_bidi_override(self) -> None:
        self.assertIn("hidden_chars", self.codes_model("Book \u202e3"))

    def test_percent_encoded_mac(self) -> None:
        pct = "".join(f"%{ord(c):02X}" for c in MAC)
        self.assertIn("encoded", self.codes_model(pct))

    def test_unicode_escape_encoded(self) -> None:
        esc = "".join(f"\\u{ord(c):04x}" for c in MAC)
        self.assertIn("encoded", self.codes_model(esc))

    def test_hex_encoded_mac(self) -> None:
        self.assertIn("encoded", self.codes_model(MAC.encode().hex()))

    def test_base64_at_every_offset(self) -> None:
        for raw in (MAC, SERIAL, UUID, "hostname: " + HOST, HOME):
            for cut in (0, 1, 2):
                text = base64.b64encode(b"x" * cut + raw.encode()).decode()
                with self.subTest(raw=raw, cut=cut):
                    codes = self.codes_model("Book " + text)
                    self.assertTrue({"encoded", "blob"} & set(codes), (text, codes))

    def test_double_base64(self) -> None:
        once = base64.b64encode(MAC.encode())
        twice = base64.b64encode(once).decode()
        codes = self.codes_model("Book " + twice)
        self.assertTrue({"encoded", "blob"} & set(codes), codes)

    def test_split_by_spaces_mac_and_uuid(self) -> None:
        self.assertIn("mac", self.codes_model(" ".join(MAC.split(":"))))
        self.assertIn("uuid", self.codes_model("uuid " + " ".join(UUID)))


class Hostile(Base):
    def test_nesting_100_levels(self) -> None:
        raw = b'{"devices": [], "x": ' + b"[" * 100 + b"]" * 100 + b"}"
        code, _, err = self.run_cli(self.file(raw))
        self.assertEqual(code, 2)
        self.assertIn("deeper", err)

    def test_nesting_just_over_the_limit(self) -> None:
        ok = b'{"devices": [], "x": ' + b"[" * 6 + b"]" * 6 + b"}"  # depth 8, an unknown field
        self.assertEqual(self.run_cli(self.file(ok))[0], 1)  # parsed: only the unknown field
        self.assertNotIn("deeper", self.run_cli(self.file(ok))[2])
        deep = b'{"devices": [], "x": ' + b'{"a": ' * 8 + b"1" + b"}" * 8 + b"}"
        self.assertEqual(self.run_cli(self.file(deep))[0], 2)

    def test_brackets_inside_strings_do_not_count_as_depth(self) -> None:
        self.assertEqual(chk.depth_of('{"model": "' + "[" * 50 + '\\"" + "[[[["}'), 1)

    def test_big_numbers(self) -> None:
        raw = b'{"memory_gib": ' + b"9" * 5000 + b"}"
        code, _, err = self.run_cli(self.file(raw))
        self.assertEqual(code, 2)
        self.assertIn("NaN", err)
        raw = b'{"memory_gib": ' + b"9" * 30 + b"}"
        code, _, err = self.run_cli(self.file(raw))
        self.assertEqual(code, 1)
        self.assertIn("big_number", err)

    def test_big_number_in_unknown_field(self) -> None:
        raw = b'{"devices": [], "n": ' + b"8" * 25 + b"}"
        code, _, err = self.run_cli(self.file(raw))
        self.assertEqual(code, 1)
        self.assertIn("big_number", err)

    def test_nan_and_infinity(self) -> None:
        for word in (b"NaN", b"Infinity", b"-Infinity"):
            code, _, err = self.run_cli(self.file(b'{"memory_gib": ' + word + b"}"))
            self.assertEqual(code, 2)
            self.assertIn("NaN or Infinity", err)

    def test_nul_byte(self) -> None:
        raw = json.dumps(self.good).encode().replace(b"Book 3", b"Book\x00 3")
        code, _, err = self.run_cli(self.file(raw))
        self.assertEqual(code, 2)
        self.assertIn("NUL", err)

    def test_bom(self) -> None:
        code, _, err = self.run_cli(self.file(b"\xef\xbb\xbf" + json.dumps(self.good).encode()))
        self.assertEqual(code, 2)
        self.assertIn("byte order mark", err)

    def test_not_utf8(self) -> None:
        code, _, err = self.run_cli(self.file(b'{"model": "\xff\xfe"}'))
        self.assertEqual(code, 2)
        self.assertIn("UTF-8", err)

    def test_repeated_keys(self) -> None:
        for raw in (
            b'{"model": "a", "model": "b"}',
            b'{"model": "a", "\\u006dodel": "b"}',
            b'{"devices": [{"kind": "wifi", "kind": "sound"}]}',
        ):
            code, _, err = self.run_cli(self.file(raw))
            self.assertEqual(code, 2)
            self.assertIn("more than once", err)

    def test_long_string(self) -> None:
        code, _, err = self.run_cli(self.file(self.report(model="A" * 100_000)))
        self.assertEqual(code, 1)
        self.assertIn("long_string", err)

    def test_file_over_1_mib(self) -> None:
        raw = b'{"model": "' + b"a" * (chk.MAX_BYTES + 10) + b'"}'
        code, _, err = self.run_cli(self.file(raw))
        self.assertEqual(code, 2)
        self.assertIn("larger", err)

    def test_too_many_devices(self) -> None:
        data = self.report(devices=[{"kind": "pci", "name": "x"}] * 5000)
        code, _, err = self.run_cli(self.file(data))
        self.assertEqual(code, 1)
        self.assertIn("too_many", err)

    def test_many_findings_are_capped(self) -> None:
        data = self.report(**{f"extra{chr(97 + i // 26)}{chr(97 + i % 26)}": 1 for i in range(700)})
        res = chk.check_report(data)
        self.assertEqual(len(res.findings.items), chk.MAX_FINDINGS)
        self.assertGreater(res.findings.dropped, 0)
        code, _, err = self.run_cli(self.file(data))
        self.assertEqual(code, 1)
        self.assertIn("more findings", err)

    def test_not_json_not_object_not_report(self) -> None:
        for raw, word in (
            (b"Vilna hardware report 0.2", "not valid JSON"),
            (b"[1, 2]", "not a JSON object"),
            (b'{"hello": 1}', "none of the fields"),
            (b"", "not valid JSON"),
        ):
            code, _, err = self.run_cli(self.file(raw))
            self.assertEqual(code, 2)
            self.assertIn(word, err)

    def test_symlink_folder_fifo_missing(self) -> None:
        target = self.file(self.good)
        link = self.dir / "link.json"
        link.symlink_to(target)
        fifo = self.dir / "fifo"
        os.mkfifo(fifo)
        for path in (str(link), str(self.dir), str(fifo), str(self.dir / "none.json")):
            with self.subTest(path=path):
                code, _, _ = self.run_cli(path)
                self.assertEqual(code, 2)

    def test_folder_and_fifo_say_not_a_regular_file(self) -> None:
        fifo = self.dir / "fifo2"
        os.mkfifo(fifo)
        for path in (str(self.dir), str(fifo)):
            with self.subTest(path=path):
                code, _, err = self.run_cli(path)
                self.assertEqual(code, 2)
                self.assertIn("not a regular file", err)

    def test_escape_in_the_file_name_is_escaped(self) -> None:
        path = self.file(self.report(hostname=HOST), "bad\u001b[31m\u202ename.json")
        code, out, err = self.run_cli(path)
        self.assertEqual(code, 1)
        self.assertNotIn("\u001b", out + err)
        self.assertNotIn("\u202e", out + err)
        self.assertIn("\\u001b", err)

    def test_identifier_after_the_scan_piece_border(self) -> None:
        # A long value is scanned in overlapping pieces; the identifier sits across a border.
        text = "B " * 1990 + MAC + " " + "C " * 3000
        codes = self.codes(self.report(model=text))
        self.assertIn("long_string", codes)
        self.assertIn("mac", codes)

    def test_base64_inside_longer_text_at_every_offset(self) -> None:
        for cut in (0, 1, 2):
            text = base64.b64encode(b"x" * cut + b"serial " + MAC.encode()).decode()
            with self.subTest(cut=cut):
                self.assertIn("encoded", self.codes(self.report(model="Book " + text)))

    def test_nul_in_the_file_name_is_exit_2(self) -> None:
        code, _, err = self.run_cli("bad\x00name.json")
        self.assertEqual(code, 2)
        self.assertIn("cannot be read", err)

    def test_stdin_that_cannot_be_read_is_exit_2(self) -> None:
        class Broken:
            def read(self, _n: int) -> bytes:
                raise OSError("stdin is closed")

        old = sys.stdin
        sys.stdin = type("S", (), {"buffer": Broken()})()
        try:
            with (
                contextlib.redirect_stdout(io.StringIO()),
                contextlib.redirect_stderr(io.StringIO()) as err,
            ):
                code = chk.main(["-"], ON)
        finally:
            sys.stdin = old
        self.assertEqual(code, 2)
        self.assertIn("stdin", err.getvalue())

    def test_control_characters_are_escaped_in_output(self) -> None:
        data = self.report(**{"evil\u001b[31m\u202e": 1})
        _, _, err = self.run_cli(self.file(data))
        self.assertNotIn("\u001b", err)
        self.assertNotIn("\u202e", err)

    def test_random_garbage_never_crashes(self) -> None:
        import random

        rnd = random.Random(179)
        alphabet = b'{}[]",:0123456789abcdef.\\ /%+-=_\n\t' + "\u0455\u200b\u00e9".encode()
        for _ in range(300):
            raw = bytes(rnd.choice(alphabet) for _ in range(rnd.randint(0, 200)))
            code, _, _ = self.run_cli(self.file(raw))
            self.assertIn(code, (0, 1, 2))


class Scrub(Base):
    def test_clean_report_is_unchanged(self) -> None:
        code, out, err = self.run_cli(self.file(self.good), "--scrub")
        self.assertEqual(code, 0)
        self.assertEqual(json.loads(out), self.good)
        self.assertIn("Nothing was removed", err)

    def test_scrub_drops_fields_and_replaces_values_without_showing_them(self) -> None:
        data = self.report(model=f"Example Book 3 ({SERIAL})", hostname=HOST)
        data["devices"][1]["name"] = "Wi-Fi " + MAC
        code, out, err = self.run_cli(self.file(data), "--scrub")
        self.assertEqual(code, 1)
        clean = json.loads(out)
        self.assertNotIn("hostname", clean)
        self.assertEqual(clean["model"], "[removed]")
        self.assertEqual(clean["devices"][1]["name"], "[removed]")
        for secret in (SERIAL, MAC, HOST):
            self.assertNotIn(secret, out + err)
        self.assertIn("hostname: field dropped", err)
        self.assertIn("model: value replaced", err)
        self.assertEqual(chk.check_report(clean).findings.items, [])

    def test_scrubbed_copy_is_clean_for_every_kind(self) -> None:
        data = self.report(
            cpu="x " + DOC_IP,
            firmware="y " + UUID,
            tpm="TPM 2.0 EK abc",
            memory_gib=10**20,
            product_serial=SERIAL,
        )
        data["devices"].append("junk")
        data["no_driver"][0]["ids"] = "zz"
        clean, _ = chk.scrub(data)
        self.assertEqual(chk.check_report(clean).findings.items, [])

    def test_scrub_json(self) -> None:
        data = self.report(hostname=HOST)
        code, out, _ = self.run_cli(self.file(data), "--scrub", "--json")
        res = json.loads(out)
        self.assertEqual(res["removed"], [{"path": "hostname", "what": "field dropped"}])
        self.assertNotIn(HOST, out)
        self.assertEqual(code, 1)

    def test_scrub_does_not_change_the_input_file(self) -> None:
        data = self.report(hostname=HOST)
        path = self.file(data)
        before = Path(path).read_bytes()
        self.run_cli(path, "--scrub")
        self.assertEqual(Path(path).read_bytes(), before)


class CommandLine(Base):
    def test_flag_off_by_default(self) -> None:
        for env in ({}, {"VILNA_HW_REPORT_PRIVACY": "0"}, {"VILNA_HW_REPORT_PRIVACY": ""}):
            code, _, err = self.run_cli(self.file(self.good), env=env)
            self.assertEqual(code, 2)
            self.assertIn("switched off", err)

    def test_flag_values_on(self) -> None:
        for value in ("1", "true", "YES", "on"):
            code, _, _ = self.run_cli(self.file(self.good), env={"VILNA_HW_REPORT_PRIVACY": value})
            self.assertEqual(code, 0)

    def test_help_works_without_the_flag(self) -> None:
        code, out, _ = self.run_cli("--help", env={})
        self.assertEqual(code, 0)
        self.assertIn("--scrub", out)

    def test_wrong_call(self) -> None:
        self.assertEqual(self.run_cli()[0], 2)
        self.assertEqual(self.run_cli(self.file(self.good), "--nope")[0], 2)

    def test_findings_give_exit_1(self) -> None:
        code, out, err = self.run_cli(self.file(self.report(model="Book " + MAC)))
        self.assertEqual(code, 1)
        self.assertIn("[mac]", err)
        self.assertNotIn(MAC, out + err)
        self.assertIn("1 errors", out)

    def test_json_output(self) -> None:
        code, out, _ = self.run_cli(self.file(self.report(model="Book " + MAC)), "--json")
        res = json.loads(out)
        self.assertEqual(res["exit"], 1)
        self.assertEqual(res["findings"][0]["code"], "mac")
        self.assertEqual(code, 1)

    def test_stdin(self) -> None:
        code, _, _ = self.run_cli("-", stdin=json.dumps(self.good).encode())
        self.assertEqual(code, 0)
        code, _, _ = self.run_cli("-", stdin=json.dumps(self.report(hostname=HOST)).encode())
        self.assertEqual(code, 1)
        code, _, _ = self.run_cli("-", stdin=b" " * (chk.MAX_BYTES + 1))
        self.assertEqual(code, 2)

    def test_bad_language(self) -> None:
        self.assertEqual(self.run_cli(self.file(self.good), "--lang", "xx")[0], 2)

    def test_findings_never_contain_values(self) -> None:
        data = self.report(model=f"Book ({SERIAL}) " + MAC, firmware=HOME)
        data["extra"] = {"user": USER, "ip": DOC_IP}
        _, out, err = self.run_cli(self.file(data), "--json")
        for secret in (SERIAL, MAC, USER, DOC_IP):
            self.assertNotIn(secret, out + err)


def _mo(mapping: dict[str, str]) -> bytes:
    import struct

    keys = sorted(mapping)
    ids = b"\x00".join(k.encode() for k in keys) + b"\x00"
    strs = b"\x00".join(mapping[k].encode() for k in keys) + b"\x00"
    n = len(keys)
    start = 7 * 4 + 16 * n
    o_ids, o_strs = [], []
    off = start
    for k in keys:
        b = k.encode()
        o_ids.append((len(b), off))
        off += len(b) + 1
    for k in keys:
        b = mapping[k].encode()
        o_strs.append((len(b), off))
        off += len(b) + 1
    out = struct.pack("<Iiiiiii", 0x950412DE, 0, n, 7 * 4, 7 * 4 + 8 * n, 0, 0)
    for ln, o in o_ids:
        out += struct.pack("<ii", ln, o)
    for ln, o in o_strs:
        out += struct.pack("<ii", ln, o)
    return out + ids + strs


class Languages(Base):
    def test_fifteen_languages(self) -> None:
        self.assertEqual(tuple(chk.LANGUAGES), LANGS)
        self.assertEqual(len(set(LANGS)), 15)

    def test_every_language_is_accepted(self) -> None:
        p = self.file(self.good)
        for lang in LANGS:
            with self.subTest(lang=lang):
                code, out, _ = self.run_cli(p, "--lang", lang)
                self.assertEqual(code, 0)
                self.assertIn("clean", out)

    def test_catalogue_translates_and_bad_translation_falls_back(self) -> None:
        key = chk.M["clean"]
        for lang, good in (("uk", "Звіт чистий."), ("es", "El informe esta limpio.")):
            d = self.dir / lang / "LC_MESSAGES"
            d.mkdir(parents=True)
            (d / f"{chk.DOMAIN}.mo").write_bytes(
                _mo({"": "Content-Type: text/plain; charset=UTF-8\n", key: good})
            )
        p = self.file(self.good)
        self.assertIn(
            "Звіт чистий.", self.run_cli(p, "--lang", "uk", "--localedir", str(self.dir))[1]
        )
        self.assertIn(
            "El informe esta limpio.",
            self.run_cli(p, "--lang", "es", "--localedir", str(self.dir))[1],
        )
        d = self.dir / "pl" / "LC_MESSAGES"
        d.mkdir(parents=True)
        (d / f"{chk.DOMAIN}.mo").write_bytes(
            _mo({"": "Content-Type: text/plain; charset=UTF-8\n", chk.M["found"]: "{evil}"})
        )
        bad = self.file(self.report(hostname=HOST), "bad.json")
        self.assertIn(
            "1 errors", self.run_cli(bad, "--lang", "pl", "--localedir", str(self.dir))[1]
        )

    def test_messages_are_english_keys_with_known_placeholders(self) -> None:
        import re

        for key, text in chk.M.items():
            with self.subTest(key=key):
                self.assertTrue(text.isascii())
                for ph in re.findall(r"\{([^}]*)\}", text):
                    self.assertIn(
                        ph,
                        {
                            "path",
                            "key",
                            "limit",
                            "kind_name",
                            "why",
                            "count",
                            "errors",
                            "warnings",
                            "what",
                        },
                    )


if __name__ == "__main__":
    unittest.main()
