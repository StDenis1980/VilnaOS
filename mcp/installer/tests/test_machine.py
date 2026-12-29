# SPDX-License-Identifier: Apache-2.0
"""The real computer's programs: their output is read untranslated."""

from __future__ import annotations

import struct
import subprocess

from vilna_mcp_installer import machine


def test_programs_whose_output_is_read_run_untranslated():
    env = machine.untranslated_env({"LANGUAGE": "uk", "LANG": "uk_UA.UTF-8", "PATH": "/usr/bin"})
    assert "LANGUAGE" not in env
    assert env["LC_ALL"] == "C.UTF-8"
    assert env["PATH"] == "/usr/bin"


def test_nmcli_runs_untranslated_when_the_installer_speaks_ukrainian(monkeypatch):
    """The installer sets LANGUAGE for GTK; «connected» must still read as such."""
    seen = {}

    def run(argv, **kwargs):
        seen.update(kwargs.get("env") or {})
        return subprocess.CompletedProcess(argv, 0, stdout="ethernet:connected\n", stderr="")

    monkeypatch.setenv("LANGUAGE", "uk")
    monkeypatch.setattr(machine.subprocess, "run", run)
    assert machine.Machine().wired()
    assert "LANGUAGE" not in seen and seen["LC_ALL"] == "C.UTF-8"


def _der(tag: int, *parts: bytes) -> bytes:
    body = b"".join(parts)
    size = len(body).to_bytes(2, "big")
    return bytes([tag, 0x82]) + size + body


def _signature_list(name: str) -> bytes:
    """An EFI_SIGNATURE_LIST with one certificate whose subject is ``name``."""
    attribute = _der(0x30, _der(0x06, b"\x55\x04\x03"), _der(0x13, name.encode()))
    subject = _der(0x30, _der(0x31, attribute))
    tbs = _der(0x30, _der(0xA0, b""), *[_der(0x30)] * 4, subject)
    entry = bytes(16) + _der(0x30, tbs)
    head = struct.pack("<III", 28 + len(entry), 0, len(entry))
    return machine.EFI_CERT_X509 + head + entry


def test_secure_boot_certs_are_read_from_the_firmware_databases(tmp_path):
    assert machine.secure_boot_certs(tmp_path) is None
    attributes = b"\x27\0\0\0"
    db = _signature_list("Some Maker CA") + _signature_list(machine.MICROSOFT_2011)
    (tmp_path / machine.EFI_DB).write_bytes(attributes + db)
    assert machine.secure_boot_certs(tmp_path) == {
        "db_2011": True,
        "db_2023": False,
        "kek_2023": False,
    }
    (tmp_path / machine.EFI_DB).write_bytes(
        attributes + db + _signature_list(machine.MICROSOFT_2023)
    )
    (tmp_path / machine.EFI_KEK).write_bytes(
        attributes + _signature_list(machine.MICROSOFT_KEK_2023)
    )
    assert machine.secure_boot_certs(tmp_path) == {
        "db_2011": True,
        "db_2023": True,
        "kek_2023": True,
    }


def test_a_damaged_firmware_database_gives_no_answer_and_no_crash(tmp_path):
    good = b"\x27\0\0\0" + _signature_list(machine.MICROSOFT_2023)
    for data in [good[:n] for n in range(0, len(good), 3)]:
        (tmp_path / machine.EFI_DB).write_bytes(data)
        assert machine.secure_boot_certs(tmp_path) is None
    for i in range(len(good)):
        (tmp_path / machine.EFI_DB).write_bytes(good[:i] + b"\xff" + good[i + 1 :])
        machine.secure_boot_certs(tmp_path)  # any answer, never an exception
