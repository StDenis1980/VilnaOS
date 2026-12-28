# SPDX-License-Identifier: GPL-3.0-or-later
"""Tests of obs/packages/vilna-shim-check on small made-up EFI programs."""

from __future__ import annotations

import importlib.machinery
import importlib.util
import struct
import sys
import tempfile
import unittest
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[1] / "obs/packages/vilna-shim-check/vilna-shim-check"
loader = importlib.machinery.SourceFileLoader("shim_check", str(SCRIPT))
spec = importlib.util.spec_from_loader(loader.name, loader)
assert spec is not None
shim_check = importlib.util.module_from_spec(spec)
sys.dont_write_bytecode = True
loader.exec_module(shim_check)

CA_2011, CA_2023 = shim_check.REQUIRED


def der(tag: int, *parts: bytes) -> bytes:
    body = b"".join(parts)
    if len(body) < 128:
        return bytes([tag, len(body)]) + body
    size = len(body).to_bytes(4, "big").lstrip(b"\0")
    return bytes([tag, 0x80 | len(size)]) + size + body


def signature(issuer: str) -> bytes:
    """The parts of a PKCS#7 SignedData that the check reads."""
    attribute = der(0x30, der(0x06, b"\x55\x04\x03"), der(0x13, issuer.encode()))
    name = der(0x30, der(0x31, attribute))
    signer = der(0x30, der(0x02, b"\x01"), der(0x30, name, der(0x02, b"\x05")))
    signed = der(0x30, der(0x02, b"\x01"), der(0x31), der(0x30), der(0x31, signer))
    return der(0x30, der(0x06, b"\x2a"), der(0xA0, signed))


def efi(*issuers: str) -> bytes:
    """A PE32+ header with one certificate table entry per issuer."""
    table = b""
    for issuer in issuers:
        pkcs7 = signature(issuer)
        entry = struct.pack("<IHH", 8 + len(pkcs7), 0x200, 2) + pkcs7
        table += entry + b"\0" * (-len(entry) % 8)
    pe = bytearray(512)
    pe[:2] = b"MZ"
    struct.pack_into("<I", pe, 0x3C, 0x40)
    pe[0x40:0x44] = b"PE\0\0"
    struct.pack_into("<H", pe, 0x40 + 24, 0x20B)
    struct.pack_into("<II", pe, 0x40 + 24 + 112 + 32, len(pe), len(table))
    return bytes(pe) + table


class ShimCheckTest(unittest.TestCase):
    def run_check(self, data: bytes) -> str | None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "shim.efi"
            path.write_bytes(data)
            return shim_check.check(path)

    def test_both_certificates_pass(self):
        self.assertIsNone(self.run_check(efi(CA_2011, CA_2023, "openSUSE Secure Boot CA")))

    def test_one_certificate_is_not_enough(self):
        for only, missing in ((CA_2011, CA_2023), (CA_2023, CA_2011)):
            error = self.run_check(efi(only, "openSUSE Secure Boot CA"))
            self.assertIn(f"not signed by «{missing}»", error)

    def test_broken_files_are_refused_without_a_crash(self):
        good = efi(CA_2011, CA_2023)
        cut = [good[:n] for n in range(0, len(good), 7)]
        flipped = [good[:i] + b"\xff" + good[i + 1 :] for i in range(len(good))]
        for data in cut:
            self.assertIsNotNone(self.run_check(data))
        for data in flipped:
            self.run_check(data)  # any answer, never an exception

    def test_exit_code(self):
        with tempfile.TemporaryDirectory() as tmp:
            good, bad = Path(tmp) / "a.efi", Path(tmp) / "b.efi"
            good.write_bytes(efi(CA_2011, CA_2023))
            bad.write_bytes(efi(CA_2011))
            self.assertEqual(shim_check.main([str(good)]), 0)
            self.assertEqual(shim_check.main([str(good), str(bad)]), 1)


if __name__ == "__main__":
    unittest.main()
