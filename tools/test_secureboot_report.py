#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Tests of tools/secureboot_report.py (D182): recorded output of mokutil, bootctl and
efi-readvar, EFI variable dumps, the MOK keys, the SBAT level, the advice, the command line,
the 15 languages and a hostile corpus.

Every input is made up here, in a temporary folder. The certificates are invented test
certificates made once with openssl; their serial numbers and fingerprints belong to no
real key. Nothing runs mokutil, bootctl or efi-readvar, and nothing uses the network or root.
"""

from __future__ import annotations

import base64
import contextlib
import hashlib
import io
import json
import os
import random
import struct
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import secureboot_report as sb  # noqa: E402

TOOL = HERE / "secureboot_report.py"
ON = {"VILNA_SECUREBOOT_REPORT": "1"}
LANGS = (
    "uk", "en", "es", "pl", "de", "fr", "it", "ro",
    "cs", "lt", "ca", "ca@valencia", "gl", "eu", "pt",
)  # fmt: skip

# Invented certificates (DER, base64).
CERT_A = base64.b64decode(
    "MIIDTzCCAjegAwIBAgIUYVm5/S162nSDqT+VLp0BS6nNIyswDQYJKoZIhvcNAQELBQAwNzEfMB0GA1UEAwwW"
    "RXhhbXBsZSBWaWxuYSBUZXN0IEtleTEUMBIGA1UECgwLRXhhbXBsZSBPcmcwHhcNMjYxMjE2MTY1NDAxWhcN"
    "MjcwMTE1MTY1NDAxWjA3MR8wHQYDVQQDDBZFeGFtcGxlIFZpbG5hIFRlc3QgS2V5MRQwEgYDVQQKDAtFeGFt"
    "cGxlIE9yZzCCASIwDQYJKoZIhvcNAQEBBQADggEPADCCAQoCggEBAKFiySgRNUNfi8lbXvGGqC8qtthFDR92"
    "XhxVHTuKnOhQWYOZEQRb5ORQT2SAW3nZCVo0SEeTWBm7gRbaM8eaCPoEv+h4iGcKczzdeG7vD3g3qWDG97OM"
    "yyAqCeh/UflR6fihynz5VZk5jiTjfwkX/MCXZL7e8fGXIc+mZApvyIo1l6aQTlzW4ydmrHjVHIJYhPNt"
    "ml7sBzyaJOMbs7KecypiOmi/D/FM0J73bpnlPgUNa5ClbhMc/dluJIfIE4kExaA0V25CeJpAjM0qv2v2xbnp"
    "nHWJUyzIoVWf+Q6IvTHqQM9NPOrzV8Hx7xeeYbF1u/W8dk0Tr8CgPHChRDnSUUECAwEAAaNTMFEwHQYDVR0O"
    "BBYEFGrNiMB6yMWw25r65aA5dH4+kknWMB8GA1UdIwQYMBaAFGrNiMB6yMWw25r65aA5dH4+kknWMA8GA1Ud"
    "EwEB/wQFMAMBAf8wDQYJKoZIhvcNAQELBQADggEBAFtZZOIGW7R/ZFi9mlgCktc/BJ8fVkpkZuXmIfhWVdKt"
    "Xkx5AahAacRJb39EMqhM9mdiMS2z+acdl3bKRtZvV4rScSLNunyVxPHKHSKKdkRdpSlr2SYtv07KQBZRFjCi"
    "6LvbLDvcbbjRm+tkRsR3+aie5jPtWZsvvP4Ifoq1DhXa4chMH/hp8f7Fm2XxSuU6cG2O60LpYPIWbvLNysY0"
    "O4oc2tW8eJwFqj0CdSVWq6cBsfF6VO+ImNlpjcB68d+02lsLyTl4AzdWaVrnMXgF+MWGczCZ6/ZleoCBakXF"
    "UVRJbotr6kmlMkIb3GWOLgwwDzwjNoQyqB9FChidJ+OvICI="
)
CERT_B = base64.b64decode(
    "MIIDRzCCAi+gAwIBAgIUcQxQRN6EX6xXalSXnYXEe4MXRdcwDQYJKoZIhvcNAQELBQAwMzEbMBkGA1UEAwwS"
    "RXhhbXBsZSBTZWNvbmQgTU9LMRQwEgYDVQQKDAtFeGFtcGxlIE9yZzAeFw0yNjEyMTYxNjU4NDZaFw0yNzAx"
    "MTUxNjU4NDZaMDMxGzAZBgNVBAMMEkV4YW1wbGUgU2Vjb25kIE1PSzEUMBIGA1UECgwLRXhhbXBsZSBPcmcw"
    "ggEiMA0GCSqGSIb3DQEBAQUAA4IBDwAwggEKAoIBAQCjAbeR7vbuqvesT6VUyyHJTKlDMmJecRHF5cBMAMPW"
    "Qo+oa7hQb7IT0MWXkL7+K0qLxPTTcHp8DtdPv9esYuVohXGVj9LR9MQunJHIjaSWjJOMYYXUDQ2xCYGJWPr"
    "bcequht1H6IT+6NzT71Jmi1N6+jmeejAgqJk4gZNs+U61P1b1ZPuN+LBbwpbuDDXq5n/qFne2ZJuNbcerTxP"
    "CbVeF7Qf0SeQ93HHRCrFBZPbq5BirWiJHYhA4mmKI+rMNahp2xzc4I4iX/ZbC2fdK/O8wbyevV7IKH017tr"
    "dEIJqdEkoC4Xa86PGEaYC8Tz7Y5u/nQsdLRQRiWUyPEM61g5XfAgMBAAGjUzBRMB0GA1UdDgQWBBRyEwSslC"
    "55q8cU+73pzBbBMvOkYzAfBgNVHSMEGDAWgBRyEwSslC55q8cU+73pzBbBMvOkYzAPBgNVHRMBAf8EBTAD"
    "AQH/MA0GCSqGSIb3DQEBCwUAA4IBAQBMPF8fUYSTVHvxsSmU5FIiGpXXUcrqp0Lxp6fiZnV3noN6+0AmuvsO"
    "b4tCP+lnlor2AU7RIzUnesvTQSOCdBKhM+oczKGj7+ZsB7ykMVryOJIIU5jbDm6GdX4PritmHG2hFjO9Gvk0"
    "kVpLL5IFijIIOM1mQfMz+EmvVTbS55H5HQVElcowYIOHKXeuBFxAfvjcN4hJWrchwGSK+8pDsWfLjebLI7vT"
    "TR8MhyNUDnL91F/lYaQuN/GHGJucrTulH2EEulU+bfRlH/RxgVXMxzFseuPYbl75WfyDFYh4LurxAODtSB"
    "LET4IFTN1Ady2PPgL0zK2xAV83RgT9HSGsMhik"
)
CERT_C = base64.b64decode(
    "MIIBvDCCAWOgAwIBAgIUPO7GK7twZunECenl5qxUWJDfnQYwCgYIKoZIzj0EAwIwNDEUMBIGA1UECgwL"
    "RXhhbXBsZSBPcmcxHDAaBgNVBAMME0V4YW1wbGUgRUMgS2V5LCBMdGQwHhcNMjYxMjE2MTY1ODU1WhcN"
    "MjcwMTE1MTY1ODU1WjA0MRQwEgYDVQQKDAtFeGFtcGxlIE9yZzEcMBoGA1UEAwwTRXhhbXBsZSBFQyBL"
    "ZXksIEx0ZDBZMBMGByqGSM49AgEGCCqGSM49AwEHA0IABD1WSS1TnikPBEN1mxP/FwSH7Cz+fLgsa7F4"
    "FeIToDT+Mz0E4vTQvyUlLIsmvLTCZo79e67ckDdhPhCCedba4+qjUzBRMB0GA1UdDgQWBBSyg7p1jNH7"
    "+/9sewI5UhNcFldMJjAfBgNVHSMEGDAWgBSyg7p1jNH7+/9sewI5UhNcFldMJjAPBgNVHRMBAf8EBTAD"
    "AQH/MAoGCCqGSM49BAMCA0cAMEQCIDir00+GGsgBK/cHPK0cvvM6GaPll3Jv3GrAFCugOunhAiBHIPj5"
    "+zs+so+1WsOg1ExC9Rb03hWNKYS9TFM575dNCQ=="
)
SHA_A = hashlib.sha256(CERT_A).hexdigest()
SHA_B = hashlib.sha256(CERT_B).hexdigest()
SHA_C = hashlib.sha256(CERT_C).hexdigest()
SHA1_A = hashlib.sha1(CERT_A).hexdigest()

GUID = "8be4df61-93ca-11d2-aa0d-00e098032b8c"
SHIM_GUID = "605dab50-e046-4300-abb6-3dd810dd8b23"
X509_GUID = bytes.fromhex("a5c059a1e4944aa787b5ab155c2bf072")
SHA256_GUID = bytes.fromhex("2616c4c14c509240aca941f936934328")


def colon(h: str) -> str:
    return ":".join(h[i : i + 2] for i in range(0, len(h), 2)).upper()


def var(value: bytes, attrs: bytes = b"\x06\x00\x00\x00") -> bytes:
    return attrs + value


def siglist(guid: bytes, ders: list[bytes]) -> bytes:
    size = 28 + sum(16 + len(d) for d in ders)
    out = guid + struct.pack("<III", size, 0, 16 + len(ders[0]))
    for d in ders:
        out += bytes(16) + d
    return out


def pem(der: bytes) -> str:
    b = base64.b64encode(der).decode()
    lines = [b[i : i + 64] for i in range(0, len(b), 64)]
    return "-----BEGIN CERTIFICATE-----\n" + "\n".join(lines) + "\n-----END CERTIFICATE-----\n"


def enrolled_text(cn: str, sha1: str, extra: str = "") -> str:
    """What mokutil --list-enrolled prints for one key (openssl-style text, SHA-1)."""
    return (
        "[key 1]\n"
        f"SHA1 Fingerprint: {colon(sha1)}\n"
        "Certificate:\n"
        "    Data:\n"
        "        Version: 3 (0x2)\n"
        "        Serial Number:\n"
        "            61:59:b9:fd:2d:7a:da:74:83:a9:3f:95:2e:9d:01:4b:a9:cd:23:2b\n"
        "        Signature Algorithm: sha256WithRSAEncryption\n"
        f"        Issuer: CN={cn}, O=Example Org\n"
        "        Validity\n"
        "            Not Before: Dec 16 16:54:01 2026 GMT\n"
        "            Not After : Jan 15 16:54:01 2027 GMT\n"
        f"        Subject: CN={cn}, O=Example Org\n"
        "        Subject Public Key Info:\n"
        "            Public Key Algorithm: rsaEncryption\n"
        "                Public-Key: (2048 bit)\n"
        "                Modulus:\n"
        "                    00:a1:62:c9:28:11:35:43:5f:8b:c9:5b:5e:f1:86:\n"
        "                    a8:2f:2a:b6:d8:45:0d:1f:76:5e:1c:55:1d:3b:8a\n"
        "    Signature Algorithm: sha256WithRSAEncryption\n"
        "    Signature Value:\n"
        "        5b:59:64:e2:06:5b:b4:7f:64:58:bd:9a:58:02:92:d7:3f:04\n" + extra
    )


BOOTCTL_ON = """System:
      Firmware: UEFI 2.70 (American Megatrends 5.17)
 Firmware Arch: x64
   Secure Boot: enabled (user)
  TPM2 Support: yes
 Boot into FW: supported

Current Boot Loader:
      Product: systemd-boot 257
     Features: + Boot counting
"""

READVAR = """Variable PK, length 851
PK: List 0, type X509
    Signature 0, size 823, owner 77fa9abd-0359-4d32-bd60-28f4e78f784b
    Subject:
        CN=Example Platform Key
    Issuer:
        CN=Example Platform Key

Variable db, length 1700
db: List 0, type X509
    Signature 0, size 823, owner 77fa9abd-0359-4d32-bd60-28f4e78f784b
    Subject:
        CN=Example UEFI CA
    Issuer:
        CN=Example UEFI CA

Variable dbx has no entries
Variable MokList, length 1710
MokList: List 0, type X509
    Signature 0, size 823, owner 605dab50-e046-4300-abb6-3dd810dd8b23
    Subject:
        CN=Example Vilna Test Key
    Issuer:
        CN=Example Vilna Test Key

MokList: List 1, type X509
    Signature 0, size 823, owner 605dab50-e046-4300-abb6-3dd810dd8b23
    Subject:
        CN=Example Second MOK
    Issuer:
        CN=Example Second MOK
"""


class Base(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self._tmp.name)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def put(self, name: str, data: bytes | str) -> str:
        p = self.dir / name
        p.parent.mkdir(parents=True, exist_ok=True)
        if isinstance(data, str):
            data = data.encode("utf-8")
        p.write_bytes(data)
        return str(p)

    def run_tool(self, *args: str, env: dict | None = None) -> tuple[int, str, str]:
        e = dict(os.environ)
        e.pop("VILNA_SECUREBOOT_REPORT", None)
        e.update(ON if env is None else env)
        r = subprocess.run(
            [sys.executable, str(TOOL), *args],
            capture_output=True, text=True, env=e, timeout=60,
        )  # fmt: skip
        return r.returncode, r.stdout, r.stderr

    def report(self, *args: str) -> tuple[int, dict, str]:
        code, out, err = self.run_tool("report", *args, "--json")
        return code, json.loads(out), err

    def codes(self, rep: dict) -> list[str]:
        return [p["code"] for p in rep["problems"]]


# --- mokutil --sb-state ----------------------------------------------------------------------


class SbState(Base):
    def state(self, text: str | bytes) -> tuple[int, dict]:
        code, rep, _ = self.report("--sb-state", self.put("sb.txt", text))
        return code, rep

    def test_enabled(self):
        code, rep = self.state("SecureBoot enabled\n")
        self.assertEqual((code, rep["secure_boot"]), (0, "on"))

    def test_disabled(self):
        code, rep = self.state("SecureBoot disabled\n")
        self.assertEqual((code, rep["secure_boot"]), (0, "off"))

    def test_setup_mode_second_line(self):
        code, rep = self.state("SecureBoot disabled\nPlatform is in Setup Mode\n")
        self.assertEqual(rep["secure_boot"], "setup")
        self.assertIs(rep["setup_mode"], True)

    def test_not_supported(self):
        code, rep = self.state("This system doesn't support Secure Boot\n")
        self.assertEqual(rep["secure_boot"], "unknown")

    def test_efi_not_supported(self):
        _, rep = self.state("EFI variables are not supported on this system\n")
        self.assertEqual(rep["secure_boot"], "unknown")

    def test_languages(self):
        cases = {
            "SecureBoot aktiviert\n": "on",
            "SecureBoot deaktiviert\n": "off",
            "SecureBoot activado\n": "on",
            "SecureBoot desactivado\n": "off",
            "SecureBoot activé\n": "on",
            "SecureBoot désactivé\n": "off",
            "SecureBoot abilitato\n": "on",
            "SecureBoot wyłączony\n": "off",
            "SecureBoot увімкнено\n": "on",
            "SecureBoot вимкнено\n": "off",
            "SecureBoot zapnuto\n": "on",
        }
        for text, want in cases.items():
            with self.subTest(text=text):
                _, rep = self.state(text)
                self.assertEqual(rep["secure_boot"], want)

    def test_crlf(self):
        _, rep = self.state("SecureBoot enabled\r\n")
        self.assertEqual(rep["secure_boot"], "on")

    def test_no_final_newline(self):
        code, rep = self.state("SecureBoot enabled")
        self.assertEqual(rep["secure_boot"], "on")
        self.assertIn("truncated", self.codes(rep))

    def test_cut_word(self):
        _, rep = self.state("SecureBoot ena")
        self.assertEqual(rep["secure_boot"], "unknown")

    def test_repeated_same_state(self):
        code, rep = self.state("SecureBoot enabled\nSecureBoot enabled\n")
        self.assertEqual(rep["secure_boot"], "on")
        self.assertIn("repeated", self.codes(rep))

    def test_repeated_opposite_state(self):
        code, rep = self.state("SecureBoot enabled\nSecureBoot disabled\n")
        self.assertEqual((code, rep["secure_boot"]), (1, "unknown"))
        self.assertIn("conflict", self.codes(rep))

    def test_unknown_word(self):
        code, rep = self.state("SecureBoot maybe\n")
        self.assertEqual(rep["secure_boot"], "unknown")
        self.assertIn("unparsed", self.codes(rep))

    def test_mok_validation_disabled(self):
        _, rep = self.state("SecureBoot enabled\nMokSBState disabled\n")
        self.assertIn("mok_disabled", self.codes(rep))

    def test_empty(self):
        code, rep = self.state("")
        self.assertEqual(rep["secure_boot"], "unknown")
        self.assertIn("empty", self.codes(rep))


# --- bootctl status --------------------------------------------------------------------------


class Bootctl(Base):
    def bc(self, text: str | bytes) -> tuple[int, dict]:
        code, rep, _ = self.report("--bootctl", self.put("bootctl.txt", text))
        return code, rep

    def test_enabled_user_tpm_yes(self):
        code, rep = self.bc(BOOTCTL_ON)
        self.assertEqual((code, rep["secure_boot"], rep["tpm2"]), (0, "on", "yes"))
        self.assertIs(rep["tpm_pcr7_binding_possible"], True)

    def test_disabled(self):
        _, rep = self.bc(BOOTCTL_ON.replace("enabled (user)", "disabled"))
        self.assertEqual(rep["secure_boot"], "off")
        self.assertIs(rep["tpm_pcr7_binding_possible"], False)

    def test_tpm_no(self):
        _, rep = self.bc(BOOTCTL_ON.replace("TPM2 Support: yes", "TPM2 Support: no"))
        self.assertEqual(rep["tpm2"], "no")
        self.assertIs(rep["tpm_pcr7_binding_possible"], False)

    def test_tpm_missing(self):
        _, rep = self.bc(BOOTCTL_ON.replace("  TPM2 Support: yes\n", ""))
        self.assertIsNone(rep["tpm2"])
        self.assertIsNone(rep["tpm_pcr7_binding_possible"])

    def test_shim_product(self):
        _, rep = self.bc(BOOTCTL_ON.replace("systemd-boot 257", "shim 16.1"))
        self.assertIs(rep["shim_present"], True)

    def test_no_shim_word_is_unknown(self):
        _, rep = self.bc(BOOTCTL_ON)
        self.assertIsNone(rep["shim_present"])

    def test_no_secure_boot_line(self):
        _, rep = self.bc("System:\n  Firmware: UEFI 2.70\n")
        self.assertEqual(rep["secure_boot"], "unknown")
        self.assertIn("no_state", self.codes(rep))

    def test_repeated_tpm(self):
        _, rep = self.bc(BOOTCTL_ON + "  TPM2 Support: no\n")
        self.assertEqual(rep["tpm2"], "yes")
        self.assertIn("repeated", self.codes(rep))

    def test_setup(self):
        _, rep = self.bc(BOOTCTL_ON.replace("enabled (user)", "disabled (setup mode)"))
        self.assertEqual(rep["secure_boot"], "setup")


# --- EFI variables ---------------------------------------------------------------------------


class Efivars(Base):
    def ev(self, name: str, data: bytes) -> tuple[int, dict]:
        code, rep, _ = self.report("--efivar", self.put(name, data))
        return code, rep

    def test_secure_boot_on_raw(self):
        code, rep = self.ev(f"SecureBoot-{GUID}", var(b"\x01"))
        self.assertEqual((code, rep["secure_boot"]), (0, "on"))

    def test_secure_boot_off_raw(self):
        _, rep = self.ev(f"SecureBoot-{GUID}", var(b"\x00"))
        self.assertEqual(rep["secure_boot"], "off")

    def test_hex_dump_od(self):
        _, rep = self.ev(f"SecureBoot-{GUID}.hex", " 06 00 00 00 01\n")
        self.assertEqual(rep["secure_boot"], "on")

    def test_hex_dump_xxd(self):
        _, rep = self.ev(f"SecureBoot-{GUID}.hex", "00000000: 0600 0000 01         .....\n")
        self.assertEqual(rep["secure_boot"], "on")

    def test_hex_dump_hexdump_c(self):
        _, rep = self.ev(
            f"SecureBoot-{GUID}.hex",
            "00000000  06 00 00 00 00                    |.....|\n00000005\n",
        )
        self.assertEqual(rep["secure_boot"], "off")

    def test_plain_hex(self):
        _, rep = self.ev("SecureBoot.txt", "0600000001\n")
        self.assertEqual(rep["secure_boot"], "on")

    def test_name_equals_file(self):
        p = self.put("dump1.hex", "06 00 00 00 01\n")
        _, rep, _ = self.report("--efivar", f"SecureBoot={p}")
        self.assertEqual(rep["secure_boot"], "on")

    def test_unknown_name(self):
        code, rep = self.ev("dump.hex", "06 00 00 00 01\n")
        self.assertEqual(code, 1)
        self.assertIn("unknown_var", self.codes(rep))

    def test_setup_mode(self):
        _, rep = self.ev(f"SetupMode-{GUID}", var(b"\x01"))
        self.assertEqual(rep["secure_boot"], "setup")
        self.assertIs(rep["setup_mode"], True)

    def test_setup_mode_off_says_nothing_about_state(self):
        _, rep = self.ev(f"SetupMode-{GUID}", var(b"\x00"))
        self.assertEqual(rep["secure_boot"], "unknown")
        self.assertIs(rep["setup_mode"], False)

    def test_audit_mode(self):
        code, rep = self.ev(f"AuditMode-{GUID}", var(b"\x01"))
        self.assertEqual(rep["secure_boot"], "unknown")
        self.assertIs(rep["audit_mode"], True)

    def test_truncated_to_attributes(self):
        code, rep = self.ev(f"SecureBoot-{GUID}", b"\x06\x00\x00\x00")
        self.assertEqual((code, rep["secure_boot"]), (1, "unknown"))
        self.assertIn("short_var", self.codes(rep))

    def test_truncated_hex(self):
        code, rep = self.ev(f"SecureBoot-{GUID}.hex", "06 00 00\n")
        self.assertEqual(code, 1)
        self.assertIn("short_var", self.codes(rep))

    def test_too_long_value(self):
        code, rep = self.ev(f"SecureBoot-{GUID}", var(b"\x01\x00"))
        self.assertEqual(code, 1)
        self.assertIn("bad_value", self.codes(rep))

    def test_unexpected_value(self):
        code, rep = self.ev(f"SecureBoot-{GUID}", var(b"\x07"))
        self.assertEqual((code, rep["secure_boot"]), (1, "unknown"))
        self.assertIn("bad_value", self.codes(rep))

    def test_odd_hex(self):
        code, rep = self.ev(f"SecureBoot-{GUID}.hex", "06 00 00 00 0\n")
        self.assertEqual(code, 1)
        self.assertTrue({"odd_hex", "bad_hex"} & set(self.codes(rep)))

    def test_garbled_hex(self):
        code, rep = self.ev(f"SecureBoot-{GUID}.hex", "06 zz 00 00 01\n")
        self.assertEqual(code, 1)

    def test_empty(self):
        code, rep = self.ev(f"SecureBoot-{GUID}", b"")
        self.assertEqual(code, 1)
        self.assertIn("short_var", self.codes(rep))

    def test_conflict_with_mokutil(self):
        a = self.put("sb.txt", "SecureBoot enabled\n")
        b = self.put(f"SecureBoot-{GUID}", var(b"\x00"))
        code, rep, _ = self.report("--sb-state", a, "--efivar", b)
        self.assertEqual((code, rep["secure_boot"]), (1, "unknown"))
        self.assertIn("conflict", self.codes(rep))

    def test_agree_with_mokutil(self):
        a = self.put("sb.txt", "SecureBoot enabled\n")
        b = self.put(f"SecureBoot-{GUID}", var(b"\x01"))
        code, rep, _ = self.report("--sb-state", a, "--efivar", b)
        self.assertEqual((code, rep["secure_boot"]), (0, "on"))

    def test_moklist_raw(self):
        data = var(siglist(X509_GUID, [CERT_A]) + siglist(X509_GUID, [CERT_B]), b"\x07\x00\x00\x00")
        code, rep = self.ev(f"MokList-{SHIM_GUID}", data)
        self.assertEqual(code, 0)
        self.assertEqual(
            rep["mok_keys"],
            [{"sha256": SHA_A, "cn": "Example Vilna Test Key"},
             {"sha256": SHA_B, "cn": "Example Second MOK"}],
        )  # fmt: skip
        self.assertIs(rep["shim_present"], True)

    def test_moklist_two_in_one_list(self):
        data = var(siglist(X509_GUID, [CERT_A, CERT_A]), b"\x07\x00\x00\x00")
        _, rep = self.ev(f"MokList-{SHIM_GUID}", data)
        self.assertEqual(len(rep["mok_keys"]), 2)

    def test_moklist_hash_entries_skipped(self):
        data = var(siglist(SHA256_GUID, [bytes(32)]) + siglist(X509_GUID, [CERT_C]))
        _, rep = self.ev(f"MokList-{SHIM_GUID}", data)
        self.assertEqual(rep["mok_keys"], [{"sha256": SHA_C, "cn": "Example EC Key, Ltd"}])

    def test_moklist_cut_off(self):
        full = siglist(X509_GUID, [CERT_A]) + siglist(X509_GUID, [CERT_B])
        code, rep = self.ev(f"MokList-{SHIM_GUID}", var(full[: len(full) - 300]))
        self.assertEqual(code, 0)
        self.assertIn("truncated", self.codes(rep))
        self.assertEqual(len(rep["mok_keys"]), 1)

    def test_moklist_bad_certificate(self):
        bad = b"\x30\x82\x01\x00" + bytes(20)
        code, rep = self.ev(f"MokList-{SHIM_GUID}", var(siglist(X509_GUID, [bad])))
        self.assertEqual(code, 1)
        self.assertIn("bad_der", self.codes(rep))

    def test_moklist_size_lies(self):
        data = bytearray(siglist(X509_GUID, [CERT_A]))
        data[16:20] = struct.pack("<I", 10**6)
        code, rep = self.ev(f"MokList-{SHIM_GUID}", var(bytes(data)))
        self.assertIn("truncated", self.codes(rep))

    def test_moklist_zero_size_does_not_loop(self):
        data = X509_GUID + struct.pack("<III", 0, 0, 0)
        code, rep = self.ev(f"MokList-{SHIM_GUID}", var(data))
        self.assertIn("truncated", self.codes(rep))

    def test_moklist_hex_dump(self):
        raw = var(siglist(X509_GUID, [CERT_A]))
        text = "\n".join(raw[i : i + 16].hex(" ") for i in range(0, len(raw), 16)) + "\n"
        _, rep = self.ev(f"MokList-{SHIM_GUID}.hex", text)
        self.assertEqual(rep["mok_keys"][0]["sha256"], SHA_A)

    def test_sbat_level_variable(self):
        _, rep = self.ev(f"SbatLevel-{SHIM_GUID}", var(b"sbat,1,2025051000\nshim,4\ngrub,5\n"))
        self.assertEqual(rep["sbat"], {"level": "sbat,1,2025051000", "current": True})


# --- MOK keys ---------------------------------------------------------------------------------


class Mok(Base):
    def keys(self, text: str | bytes, opt: str = "--list-enrolled") -> tuple[int, dict]:
        code, rep, _ = self.report(opt, self.put("mok.txt", text))
        return code, rep

    def test_text_dump_cn_and_no_sha256(self):
        code, rep = self.keys(enrolled_text("Example Vilna Test Key", SHA1_A))
        self.assertEqual(rep["mok_keys"], [{"sha256": None, "cn": "Example Vilna Test Key"}])
        self.assertIn("no_sha256", self.codes(rep))
        self.assertIs(rep["shim_present"], True)

    def test_sha256_line_is_used(self):
        text = enrolled_text("Example Vilna Test Key", SHA1_A).replace(
            "[key 1]\n", f"[key 1]\nSHA256 Fingerprint: {colon(SHA_A)}\n"
        )
        code, rep = self.keys(text)
        self.assertEqual(code, 0)
        self.assertEqual(rep["mok_keys"][0]["sha256"], SHA_A)

    def test_pem_gives_sha256(self):
        text = "[key 1]\n" + pem(CERT_A)
        code, rep = self.keys(text)
        self.assertEqual(code, 0)
        self.assertEqual(rep["mok_keys"], [{"sha256": SHA_A, "cn": "Example Vilna Test Key"}])

    def test_pem_cn_with_comma(self):
        _, rep = self.keys("[key 1]\n" + pem(CERT_C))
        self.assertEqual(rep["mok_keys"][0]["cn"], "Example EC Key, Ltd")

    def test_pem_sha1_mismatch(self):
        text = f"[key 1]\nSHA1 Fingerprint: {colon(hashlib.sha1(CERT_B).hexdigest())}\n" + pem(
            CERT_A
        )
        code, rep = self.keys(text)
        self.assertEqual(code, 1)
        self.assertIn("fp_mismatch", self.codes(rep))
        self.assertIsNone(rep["mok_keys"][0]["sha256"])

    def test_pem_cut_off(self):
        text = "[key 1]\n-----BEGIN CERTIFICATE-----\n" + base64.b64encode(CERT_A).decode()[:100]
        code, rep = self.keys(text)
        self.assertEqual(code, 1)
        self.assertIn("bad_der", self.codes(rep))

    def test_two_keys(self):
        text = "[key 1]\n" + pem(CERT_A) + "[key 2]\n" + pem(CERT_B)
        _, rep = self.keys(text)
        self.assertEqual([k["sha256"] for k in rep["mok_keys"]], [SHA_A, SHA_B])

    def test_no_keys(self):
        code, rep = self.keys("MokList is empty\n")
        self.assertEqual(rep["mok_keys"], [])
        self.assertTrue(rep["mok_keys_known"])

    def test_report_has_no_certificate_body(self):
        p = self.put("mok.txt", "[key 1]\n" + pem(CERT_A))
        _, out, _ = self.run_tool("report", "--list-enrolled", p, "--json")
        self.assertNotIn("BEGIN", out)
        self.assertNotIn(base64.b64encode(CERT_A).decode()[:40], out)
        self.assertNotIn("Serial", out)
        _, out, _ = self.run_tool("report", "--list-enrolled", p)
        self.assertNotIn("BEGIN", out)

    def test_serial_number_not_in_report(self):
        p = self.put("mok.txt", enrolled_text("Example Vilna Test Key", SHA1_A))
        _, out, _ = self.run_tool("report", "--list-enrolled", p, "--json")
        self.assertNotIn("61:59", out.lower())
        self.assertNotIn(SHA1_A, out.lower())

    def test_bad_fingerprint(self):
        text = enrolled_text("Example Vilna Test Key", SHA1_A).replace(
            colon(SHA1_A), "zz:" + colon(SHA1_A)[3:]
        )
        code, rep = self.keys(text)
        self.assertEqual(code, 1)
        self.assertIn("bad_fp", self.codes(rep))

    def test_repeated_fingerprint(self):
        text = enrolled_text("Example Vilna Test Key", SHA1_A).replace(
            "[key 1]\n", f"[key 1]\nSHA1 Fingerprint: {colon(SHA1_A)}\n"
        )
        _, rep = self.keys(text)
        self.assertIn("repeated", self.codes(rep))

    def test_pending_enroll(self):
        code, rep = self.keys("[key 1]\n" + pem(CERT_B), "--list-new")
        self.assertEqual(rep["mok_pending"], 1)
        self.assertIn("pending", self.codes(rep))

    def test_pending_none(self):
        code, rep = self.keys("", "--list-new")
        self.assertEqual(rep["mok_pending"], 0)

    def test_mokutil_failure_no_shim(self):
        _, rep = self.keys("Failed to read MokListRT: No such file or directory\n")
        self.assertIsNone(rep["shim_present"])

    def test_cn_control_characters_cleaned(self):
        text = "[key 1]\n" + pem(CERT_A)
        _, rep = self.keys(text)
        self.assertTrue(rep["mok_keys"][0]["cn"].isprintable())

    def test_readvar_moklist(self):
        code, rep, _ = self.report("--efi-readvar", self.put("rv.txt", READVAR))
        self.assertEqual(
            [k["cn"] for k in rep["mok_keys"]], ["Example Vilna Test Key", "Example Second MOK"]
        )
        self.assertEqual([k["sha256"] for k in rep["mok_keys"]], [None, None])

    def test_readvar_without_moklist(self):
        text = READVAR.split("Variable MokList")[0]
        _, rep, _ = self.report("--efi-readvar", self.put("rv.txt", text))
        self.assertFalse(rep["mok_keys_known"])

    def test_der_cn_parser(self):
        self.assertEqual(sb.cert_cn(CERT_A), "Example Vilna Test Key")
        self.assertEqual(sb.cert_cn(CERT_C), "Example EC Key, Ltd")

    def test_der_garbage(self):
        for bad in (b"", b"\x30", b"\x30\x80", b"\x31\x03\x02\x01\x01", b"\x30\x84\x01"):
            with self.subTest(bad=bad), self.assertRaises(sb.DerError):
                sb.cert_cn(bad)


# --- SBAT ------------------------------------------------------------------------------------


class Sbat(Base):
    def sbat(self, text: str) -> tuple[int, dict]:
        code, rep, _ = self.report("--list-sbat", self.put("sbat.txt", text))
        return code, rep

    def test_old_level(self):
        code, rep = self.sbat("sbat,1,2024010900\nshim,4\ngrub,3\n")
        self.assertEqual(rep["sbat"], {"level": "sbat,1,2024010900", "current": False})

    def test_current_level(self):
        _, rep = self.sbat(" sbat,1,2025051000\n shim,4\n")
        self.assertIs(rep["sbat"]["current"], True)

    def test_newer_date(self):
        _, rep = self.sbat("sbat,1,2026010100\n")
        self.assertIs(rep["sbat"]["current"], True)

    def test_older_date_higher_version(self):
        _, rep = self.sbat("sbat,2,2024010100\n")
        self.assertIsInstance(rep["sbat"]["current"], bool)

    def test_none(self):
        code, rep = self.sbat("shim,4\ngrub,3\n")
        self.assertIsNone(rep["sbat"]["current"])
        self.assertIn("sbat_none", self.codes(rep))

    def test_bad_line(self):
        _, rep = self.sbat("sbat,x,2024\n")
        self.assertIn("sbat_bad", self.codes(rep))

    def test_repeated(self):
        _, rep = self.sbat("sbat,1,2024010900\nsbat,1,2025051000\n")
        self.assertEqual(rep["sbat"]["level"], "sbat,1,2024010900")
        self.assertIn("repeated", self.codes(rep))

    def test_conflict_with_variable(self):
        a = self.put("sbat.txt", "sbat,1,2024010900\n")
        b = self.put(f"SbatLevel-{SHIM_GUID}", var(b"sbat,1,2025051000\n"))
        code, rep, _ = self.report("--list-sbat", a, "--efivar", b)
        self.assertEqual(code, 1)
        self.assertIsNone(rep["sbat"]["current"])


# --- shim list -------------------------------------------------------------------------------


class Shim(Base):
    def test_shim_found(self):
        p = self.put("esp.txt", "/EFI/BOOT:\nBOOTX64.EFI\n\n/EFI/systemd:\nshim.efi\n")
        _, rep, _ = self.report("--shim", p)
        self.assertIs(rep["shim_present"], True)

    def test_shimx64(self):
        _, rep, _ = self.report("--shim", self.put("esp.txt", "grubx64.efi\nshimx64.efi\n"))
        self.assertIs(rep["shim_present"], True)

    def test_no_shim(self):
        _, rep, _ = self.report("--shim", self.put("esp.txt", "systemd-bootx64.efi\n"))
        self.assertIs(rep["shim_present"], False)

    def test_similar_name_is_not_shim(self):
        _, rep, _ = self.report("--shim", self.put("esp.txt", "shimmer.txt\nnotshim.efi\n"))
        self.assertIs(rep["shim_present"], False)


# --- advice ----------------------------------------------------------------------------------


class Advice(Base):
    def test_three_languages(self):
        for lang in ("uk", "en", "es"):
            with self.subTest(lang=lang):
                code, out, _ = self.run_tool("advice", "--advice-lang", lang)
                lines = [x for x in out.splitlines() if x.strip()]
                self.assertEqual(code, 0)
                self.assertTrue(5 <= len(lines) <= 8)
                self.assertIn("MokManager", out)
                self.assertIn("Enroll MOK", out)

    def test_default_english(self):
        _, out, _ = self.run_tool("advice")
        self.assertIn("blue MokManager", out)

    def test_languages_differ(self):
        outs = {lang: self.run_tool("advice", "--advice-lang", lang)[1] for lang in LANGS[:3]}
        self.assertEqual(len(set(outs.values())), 3)

    def test_bad_advice_language(self):
        code, _, _ = self.run_tool("advice", "--advice-lang", "de")
        self.assertEqual(code, 2)

    def test_advice_off_without_flag(self):
        code, _, err = self.run_tool("advice", env={})
        self.assertEqual(code, 2)
        self.assertIn("switched off", err)


# --- command line ----------------------------------------------------------------------------


class CommandLine(Base):
    def test_help_works_without_flag(self):
        code, out, _ = self.run_tool("--help", env={})
        self.assertEqual(code, 0)
        self.assertIn("--sb-state", out)

    def test_off_without_flag(self):
        p = self.put("sb.txt", "SecureBoot enabled\n")
        code, _, err = self.run_tool("report", "--sb-state", p, env={})
        self.assertEqual(code, 2)
        self.assertIn("VILNA_SECUREBOOT_REPORT=1", err)

    def test_flag_values(self):
        p = self.put("sb.txt", "SecureBoot enabled\n")
        for v, want in (("1", 0), ("true", 0), ("yes", 0), ("on", 0), ("0", 2), ("", 2)):
            with self.subTest(v=v):
                code, _, _ = self.run_tool(
                    "report", "--sb-state", p, env={"VILNA_SECUREBOOT_REPORT": v}
                )
                self.assertEqual(code, want)

    def test_no_input(self):
        code, _, err = self.run_tool("report")
        self.assertEqual(code, 2)
        self.assertIn("No input", err)

    def test_unknown_command(self):
        code, _, _ = self.run_tool("delete")
        self.assertEqual(code, 2)

    def test_missing_file(self):
        code, _, err = self.run_tool("report", "--sb-state", str(self.dir / "nope.txt"))
        self.assertEqual(code, 2)
        self.assertIn("does not exist", err)

    def test_directory_is_not_a_file(self):
        code, _, err = self.run_tool("report", "--sb-state", str(self.dir))
        self.assertEqual(code, 2)
        self.assertIn("not a regular file", err)

    def test_symlink_not_followed(self):
        p = self.put("sb.txt", "SecureBoot enabled\n")
        link = self.dir / "link.txt"
        link.symlink_to(p)
        code, _, err = self.run_tool("report", "--sb-state", str(link))
        self.assertEqual(code, 2)

    def test_fifo_does_not_block(self):
        fifo = self.dir / "fifo"
        os.mkfifo(fifo)
        code, _, _ = self.run_tool("report", "--sb-state", str(fifo))
        self.assertEqual(code, 2)

    def test_too_big(self):
        p = self.put("sb.txt", b"SecureBoot enabled\n" + b"x" * (1024 * 1024 + 1))
        code, _, err = self.run_tool("report", "--sb-state", p)
        self.assertEqual(code, 2)
        self.assertIn("larger", err)

    def test_strict_warnings(self):
        p = self.put("mok.txt", enrolled_text("Example Vilna Test Key", SHA1_A))
        code, _, _ = self.run_tool("report", "--list-enrolled", p)
        self.assertEqual(code, 0)
        code, _, _ = self.run_tool("report", "--list-enrolled", p, "--strict")
        self.assertEqual(code, 1)

    def test_text_output(self):
        p = self.put("sb.txt", "SecureBoot enabled\n")
        code, out, err = self.run_tool("report", "--sb-state", p)
        self.assertEqual(code, 0)
        self.assertIn("Secure Boot: on", out)
        self.assertIn("0 errors, 0 warnings", err)

    def test_json_fields(self):
        p = self.put("sb.txt", "SecureBoot enabled\n")
        _, rep, _ = self.report("--sb-state", p)
        for k in (
            "secure_boot", "shim_present", "mok_keys", "sbat", "tpm_pcr7_binding_possible",
            "problems", "exit",
        ):  # fmt: skip
            self.assertIn(k, rep)

    def test_nothing_is_written(self):
        p = self.put("sb.txt", "SecureBoot enabled\n")
        before = sorted(os.listdir(self.dir))
        self.run_tool("report", "--sb-state", p)
        self.assertEqual(sorted(os.listdir(self.dir)), before)
        self.assertEqual(Path(p).read_text(), "SecureBoot enabled\n")

    def test_runs_no_commands(self):
        src = TOOL.read_text()
        for bad in ("subprocess", "os.system", "popen", "os.exec"):
            self.assertNotIn(bad, src)

    def test_bad_lang(self):
        code, _, err = self.run_tool("report", "--lang", "xx")
        self.assertEqual(code, 2)
        self.assertIn("Unknown language", err)


# --- languages -------------------------------------------------------------------------------


class Languages(Base):
    def test_all_15_accepted(self):
        p = self.put("sb.txt", "SecureBoot enabled\n")
        for lang in LANGS:
            with self.subTest(lang=lang):
                code, out, _ = self.run_tool("report", "--sb-state", p, "--lang", lang)
                self.assertEqual(code, 0)
                self.assertIn("Secure Boot: on", out)

    def test_messages_translated_when_catalogue_exists(self):
        import struct

        def mo(mapping: dict[str, str]) -> bytes:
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

        loc = self.dir / "locale"
        head = ""
        for lang, good in (("uk", "Безпечне завантаження"), ("es", "Arranque seguro")):
            d = loc / lang / "LC_MESSAGES"
            d.mkdir(parents=True)
            (d / f"{sb.DOMAIN}.mo").write_bytes(
                mo({head: "Content-Type: text/plain; charset=UTF-8\n", "Secure Boot": good})
            )
        p = self.put("sb.txt", "SecureBoot enabled\n")
        for lang, good in (("uk", "Безпечне завантаження"), ("es", "Arranque seguro")):
            with self.subTest(lang=lang):
                code, out, _ = self.run_tool(
                    "report", "--sb-state", p, "--lang", lang, "--localedir", str(loc)
                )
                self.assertEqual(code, 0)
                self.assertIn(f"{good}: on", out)

    def test_broken_translation_falls_back(self):
        t = sb.Translator("xx", str(self.dir))
        self.assertEqual(t("Secure Boot"), "Secure Boot")

    def test_advice_has_no_english_only_lines_in_uk(self):
        for tip in sb.ADVICE["uk"]:
            self.assertTrue(any("\u0400" <= ch <= "\u04ff" for ch in tip))


# --- hostile corpus --------------------------------------------------------------------------


class Hostile(Base):
    def sb(self, data: bytes | str) -> tuple[int, dict, str]:
        return self.report("--sb-state", self.put("sb.txt", data))

    def test_nul(self):
        code, rep, _ = self.sb(b"SecureBoot enabled\x00\n")
        self.assertEqual((code, rep["secure_boot"]), (1, "unknown"))
        self.assertIn("nul", self.codes(rep))

    def test_binary_garbage(self):
        rnd = random.Random(7)
        data = bytes(rnd.randrange(1, 32) for _ in range(2000))
        code, rep, _ = self.sb(data)
        self.assertEqual(code, 1)
        self.assertIn("binary", self.codes(rep))

    def in_process(self, *args: str) -> tuple[int, str]:
        out, err = io.StringIO(), io.StringIO()
        old = os.environ.get("VILNA_SECUREBOOT_REPORT")
        os.environ["VILNA_SECUREBOOT_REPORT"] = "1"
        try:
            with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
                code = sb.main(list(args))
        finally:
            if old is None:
                os.environ.pop("VILNA_SECUREBOOT_REPORT", None)
            else:
                os.environ["VILNA_SECUREBOOT_REPORT"] = old
        return code, out.getvalue()

    def test_random_bytes_never_crash(self):
        rnd = random.Random(11)
        for i in range(60):
            data = bytes(rnd.randrange(256) for _ in range(rnd.randrange(0, 3000)))
            for opt in ("--sb-state", "--list-enrolled", "--bootctl", "--efi-readvar",
                        "--list-sbat", "--efivar"):  # fmt: skip
                p = self.put("rnd.bin", data)
                arg = f"MokList={p}" if opt == "--efivar" else p
                code, out = self.in_process("report", opt, arg, "--json")
                self.assertIn(code, (0, 1), (i, opt))
                json.loads(out)

    def test_random_text_never_crash(self):
        rnd = random.Random(5)
        pieces = ["SecureBoot enabled\n", "[key 1]\n", "Subject: CN=", "-----BEGIN CERTIFICATE-----\n",  # noqa: E501
                  ":", "30", "\u0430", "(", ")", "\x00", "sbat,1,", "Variable MokList\n",
                  "Secure Boot: ", "0" * 50, "\n", "SHA1 Fingerprint: ", "="]  # fmt: skip
        for i in range(300):
            text = "".join(rnd.choice(pieces) for _ in range(rnd.randrange(1, 40)))
            p = self.put("rt.txt", text.encode("utf-8", "surrogatepass"))
            for opt in ("--list-enrolled", "--efi-readvar", "--bootctl"):
                code, out = self.in_process("report", opt, p, "--json")
                self.assertIn(code, (0, 1), (i, opt))
                json.loads(out)

    def test_bad_utf8(self):
        code, rep, _ = self.sb(b"SecureBoot enabled\n\xff\xfe\n")
        self.assertIn("bad_utf8", self.codes(rep))

    def test_bom(self):
        code, rep, _ = self.sb(b"\xef\xbb\xbfSecureBoot enabled\n")
        self.assertEqual(rep["secure_boot"], "on")
        self.assertIn("bom", self.codes(rep))

    def test_long_line(self):
        code, rep, _ = self.sb("SecureBoot enabled " + "a" * 10000 + "\n")
        self.assertEqual(code, 1)
        self.assertIn("long_line", self.codes(rep))
        self.assertEqual(rep["secure_boot"], "unknown")

    def test_very_long_line_under_file_limit(self):
        code, rep, _ = self.sb(b"a" * (sb.MAX_FILE - 10))
        self.assertEqual(code, 1)

    def test_deep_brackets(self):
        code, rep, _ = self.sb("(" * 40 + "SecureBoot enabled" + ")" * 40 + "\n")
        self.assertIn("deep", self.codes(rep))

    def test_many_lines(self):
        code, _, err = self.run_tool("report", "--sb-state", self.put("sb.txt", "x\n" * 50_001))
        self.assertEqual(code, 2)

    def test_lookalike_enabled(self):
        code, rep, _ = self.sb("SecureBoot en\u0430bled\n")  # Cyrillic а
        self.assertEqual((code, rep["secure_boot"]), (1, "unknown"))
        self.assertIn("lookalike", self.codes(rep))

    def test_fullwidth(self):
        _, rep, _ = self.sb("ＳｅｃｕｒｅＢｏｏｔ ｅｎａｂｌｅｄ\n")
        self.assertEqual(rep["secure_boot"], "on")

    def test_hidden_characters(self):
        code, rep, _ = self.sb("SecureBoot en\u200babled\n")
        self.assertEqual(rep["secure_boot"], "on")
        self.assertIn("hidden", self.codes(rep))

    def test_bidi_in_output_escaped(self):
        p = self.put("mok.txt", "[key 1]\n" + pem(CERT_A))
        _, out, err = self.run_tool("report", "--list-enrolled", p + "\u202e")
        self.assertNotIn("\u202e", err)
        self.assertEqual(out.count("\u202e"), 0)

    def test_ansi_escape_not_printed_raw(self):
        p = self.put("sb\x1b[31m.txt", "SecureBoot maybe\n")
        _, out, err = self.run_tool("report", "--sb-state", p)
        self.assertNotIn("\x1b", err + out)

    def test_terminal_escape_in_cn_removed(self):
        self.assertEqual(sb.clean_cn("abc\x1b[31m"), "abc[31m")

    def test_many_keys_limited(self):
        text = "".join(f"[key {i}]\n" + pem(CERT_A) for i in range(1, sb.MAX_KEYS + 20))
        code, rep, _ = self.report("--list-enrolled", self.put("mok.txt", text))
        self.assertEqual(code, 1)
        self.assertIn("too_many_keys", self.codes(rep))
        self.assertLessEqual(len(rep["mok_keys"]), sb.MAX_KEYS)

    def test_deep_der(self):
        deep = b"\x30\x03" * 40 + b"\x05\x00"
        with self.assertRaises(sb.DerError):
            sb.cert_cn(deep)

    def test_der_length_bomb(self):
        with self.assertRaises(sb.DerError):
            sb.cert_cn(b"\x30\x84\xff\xff\xff\xff")

    def test_repeated_efivar_inputs(self):
        a = self.put(f"SecureBoot-{GUID}", var(b"\x01"))
        b = self.put("SecureBoot-other", var(b"\x00"))
        code, rep, _ = self.report("--efivar", a, "--efivar", b)
        self.assertEqual((code, rep["secure_boot"]), (1, "unknown"))

    def test_total_size_limit(self):
        args = []
        for i in range(9):
            args += ["--efivar", "SecureBoot=" + self.put(f"v{i}", var(b"\x01") + b" " * 0)]
        big = b"\n".join([b"00" * 16] * (sb.MAX_FILE // 33))
        args = []
        for i in range(9):
            args += ["--efivar", "MokList=" + self.put(f"m{i}.hex", big)]
        code, _, err = self.run_tool("report", *args)
        self.assertEqual(code, 2)
        self.assertIn("together", err)

    def test_filename_with_newline(self):
        p = self.put("sb\nname.txt", "SecureBoot maybe\n")
        _, out, err = self.run_tool("report", "--sb-state", p)
        self.assertNotIn("sb\nname", err)

    def test_truncated_multibyte(self):
        code, rep, _ = self.sb(b"SecureBoot enabled\n\xd0")
        self.assertIn("bad_utf8", self.codes(rep))

    def test_json_is_ascii(self):
        p = self.put("mok.txt", enrolled_text("Приклад", SHA1_A))
        _, out, _ = self.run_tool("report", "--list-enrolled", p, "--json")
        out.encode("ascii")


# --- gaps found by the mutation check ------------------------------------------------------


def der_len(n: int) -> bytes:
    if n < 0x80:
        return bytes([n])
    b = n.to_bytes((n.bit_length() + 7) // 8, "big")
    return bytes([0x80 | len(b)]) + b


def der(tag: int, body: bytes) -> bytes:
    return bytes([tag]) + der_len(len(body)) + body


def make_cert(cn: str) -> bytes:
    """A made-up certificate shape: enough DER for the CN of the subject."""
    oid_cn = bytes.fromhex("0603550403")
    atv = der(0x30, oid_cn + der(0x0C, cn.encode("utf-8")))
    subject = der(0x30, der(0x31, atv))
    empty = der(0x30, b"")
    tbs = der(
        0x30,
        der(0x02, b"\x01") + empty + empty + empty + subject + empty,
    )
    return der(0x30, tbs + empty + der(0x03, b"\x00"))


class MutationGaps(Base):
    def test_limits_are_the_documented_numbers(self):
        self.assertEqual(sb.MAX_FILE, 1024 * 1024)
        self.assertEqual(sb.MAX_LINES, 50_000)
        self.assertEqual(sb.MAX_LINE, 4096)
        self.assertEqual(sb.MAX_CN, 128)
        self.assertEqual(sb.MAX_KEYS, 256)

    def test_made_certificate_cn(self):
        self.assertEqual(sb.cert_cn(make_cert("Example Made Key")), "Example Made Key")

    def test_long_cn_is_cut(self):
        cn = sb.clean_cn("K" * 300)
        self.assertEqual(len(cn), 128)

    def test_long_cn_from_der_is_cut(self):
        data = var(siglist(X509_GUID, [make_cert("L" * 200)]))
        _, rep, _ = self.report("--efivar", self.put(f"MokList-{SHIM_GUID}", data))
        self.assertEqual(len(rep["mok_keys"][0]["cn"]), 128)

    def test_subject_cn_with_comma_in_text(self):
        text = enrolled_text("Example EC Key, Ltd", SHA1_A)
        _, rep, _ = self.report("--list-enrolled", self.put("mok.txt", text))
        self.assertEqual(rep["mok_keys"][0]["cn"], "Example EC Key, Ltd")

    def test_der_cut_off_inside(self):
        with self.assertRaises(sb.DerError):
            sb.cert_cn(b"\x30\x10\x02\x01\x01")

    def test_cut_certificate_in_moklist_gets_no_fingerprint(self):
        data = var(siglist(X509_GUID, [CERT_A[:-5]]))
        code, rep, _ = self.report("--efivar", self.put(f"MokList-{SHIM_GUID}", data))
        self.assertEqual(code, 1)
        self.assertIn("bad_der", self.codes(rep))
        self.assertEqual([k["sha256"] for k in rep["mok_keys"]], [None])

    def test_non_minimal_der_length_is_refused(self):
        # long form used for a length below 128
        with self.assertRaises(sb.DerError):
            sb._der_tlv(bytes.fromhex("308105") + b"\x02\x01\x01\x00\x00", 0, 0)

    def test_der_non_minimal_length(self):
        with self.assertRaises(sb.DerError):
            sb.cert_cn(b"\x30\x81\x03\x02\x01\x01")

    def test_der_too_deep(self):
        with self.assertRaises(sb.DerError):
            sb._der_tlv(b"\x30\x03\x02\x01\x01", 0, sb.MAX_DER_DEPTH + 1)
        tag, _, _, _ = sb._der_tlv(b"\x30\x03\x02\x01\x01", 0, sb.MAX_DER_DEPTH)
        self.assertEqual(tag, 0x30)

    def test_no_state_warning(self):
        _, rep, _ = self.report("--sb-state", self.put("sb.txt", "hello world\n"))
        self.assertIn("no_state", self.codes(rep))

    def test_unparsed_state_warning(self):
        _, rep, _ = self.report("--sb-state", self.put("sb.txt", "SecureBoot maybe\n"))
        self.assertIn("unparsed", self.codes(rep))

    def test_bootctl_unparsed(self):
        _, rep, _ = self.report("--bootctl", self.put("b.txt", "Secure Boot: maybe\n"))
        self.assertIn("unparsed", self.codes(rep))

    def test_bootctl_repeated_state(self):
        text = BOOTCTL_ON + "   Secure Boot: disabled\n"
        code, rep, _ = self.report("--bootctl", self.put("b.txt", text))
        self.assertIn("repeated", self.codes(rep))
        self.assertEqual(rep["secure_boot"], "on")

    def test_bootctl_shim_inside_word_is_not_shim(self):
        _, rep, _ = self.report(
            "--bootctl", self.put("b.txt", BOOTCTL_ON.replace("systemd-boot 257", "notshimx"))
        )
        self.assertIsNone(rep["shim_present"])

    def test_sha256_line_mismatch_with_pem(self):
        text = f"[key 1]\nSHA256 Fingerprint: {colon(SHA_B)}\n" + pem(CERT_A)
        code, rep, _ = self.report("--list-enrolled", self.put("mok.txt", text))
        self.assertEqual(code, 1)
        self.assertIn("fp_mismatch", self.codes(rep))
        self.assertIsNone(rep["mok_keys"][0]["sha256"])

    def test_audit_mode_off(self):
        _, rep, _ = self.report("--efivar", self.put(f"AuditMode-{GUID}", var(b"\x00")))
        self.assertIs(rep["audit_mode"], False)

    def test_audit_mode_on_with_secure_boot_on(self):
        a = self.put(f"AuditMode-{GUID}", var(b"\x01"))
        b = self.put(f"SecureBoot-{GUID}", var(b"\x01"))
        _, rep, _ = self.report("--efivar", a, "--efivar", b)
        self.assertEqual(rep["secure_boot"], "unknown")

    def test_moklist_cut_header(self):
        code, rep, _ = self.report("--efivar", self.put(f"MokList-{SHIM_GUID}", var(b"\x01" * 10)))
        self.assertIn("truncated", self.codes(rep))

    def test_moklist_more_than_limit(self):
        one = siglist(X509_GUID, [make_cert("Example Made Key")])
        data = var(one * (sb.MAX_KEYS + 5))
        code, rep, _ = self.report("--efivar", self.put(f"MokList-{SHIM_GUID}", data))
        self.assertEqual(code, 1)
        self.assertIn("too_many_keys", self.codes(rep))
        self.assertLessEqual(len(rep["mok_keys"]), sb.MAX_KEYS)

    def test_pending_from_variable(self):
        data = var(siglist(X509_GUID, [CERT_A]))
        _, rep, _ = self.report("--efivar", self.put(f"MokListNew-{SHIM_GUID}", data))
        self.assertEqual(rep["mok_pending"], 1)
        self.assertIn("pending", self.codes(rep))

    def test_lookalike_in_fingerprint_line(self):
        text = enrolled_text("Example Vilna Test Key", SHA1_A).replace(
            "SHA1 Fingerprint", "SH\u04101 Fingerprint"
        )
        code, rep, _ = self.report("--list-enrolled", self.put("mok.txt", text))
        self.assertIn("lookalike", self.codes(rep))

    def test_lookalike_in_bootctl(self):
        code, rep, _ = self.report("--bootctl", self.put("b.txt", "Secure Boot: en\u0430bled\n"))
        self.assertIn("lookalike", self.codes(rep))
        self.assertEqual(rep["secure_boot"], "unknown")

    def test_name_equals_existing_file_with_equals(self):
        # "SecureBoot=" is honoured even when a file of that literal name exists.
        odd = self.put("SecureBoot=odd", var(b"\x01"))
        cwd = os.getcwd()
        os.chdir(self.dir)
        try:
            code, out, err = self.run_tool("report", "--efivar", "SecureBoot=odd")
        finally:
            os.chdir(cwd)
        self.assertTrue(Path(odd).exists())
        # NAME= wins: the path is "odd", which does not exist.
        self.assertEqual(code, 2)
        self.assertIn("odd: the file does not exist", err)

    def test_translation_with_wrong_placeholders_falls_back(self):
        class Fake:
            def gettext(self, text):
                return "changed {other}"

        t = sb.Translator.__new__(sb.Translator)
        t._t = Fake()
        self.assertEqual(t("line {line}: x"), "line {line}: x")
        self.assertEqual(t("plain"), "plain")
        self.assertEqual(t("line {line}: x"), "line {line}: x")


if __name__ == "__main__":
    unittest.main()
