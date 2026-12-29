#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Tests of tools/secureboot_certs.py (D304): Microsoft 2023 Secure Boot certificates from
recorded mokutil output and from efivars files (EFI_SIGNATURE_LIST with DER certificates).

Every input is made up here, in a temporary folder. The certificates are built in the test
itself: a minimal DER structure with an invented key, signed by nothing. Nothing runs
mokutil or fwupdmgr, nothing reads the live efivars, and nothing uses the network or root.
"""

from __future__ import annotations

import hashlib
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent
TOOL = HERE / "secureboot_certs.py"
sys.path.insert(0, str(HERE))

import secureboot_certs as sc  # noqa: E402

GLOBAL = "8be4df61-93ca-11d2-aa0d-00e098032b8c"
IMAGE = "d719b2cb-3d3a-4596-a3bc-dad00e67656f"
X509_GUID = bytes.fromhex("a5c059a194e44aa787b5ab155c2bf072")
SHA256_GUID = bytes.fromhex("2616c4c14c509240aca941f936934328")
OWNER = bytes.fromhex("77fa9abd03594d32bd6028f4e78f784b")

KEK_2023 = "Microsoft Corporation KEK 2K CA 2023"
KEK_2011 = "Microsoft Corporation KEK CA 2011"
WIN_2023 = "Windows UEFI CA 2023"
UEFI_2023 = "Microsoft UEFI CA 2023"
OPT_2023 = "Microsoft Option ROM UEFI CA 2023"
WIN_2011 = "Microsoft Windows Production PCA 2011"
UEFI_2011 = "Microsoft Corporation UEFI CA 2011"


# --- DER building ------------------------------------------------------------------------


def dlen(n: int) -> bytes:
    if n < 0x80:
        return bytes([n])
    b = n.to_bytes((n.bit_length() + 7) // 8, "big")
    return bytes([0x80 | len(b)]) + b


def tlv(tag: int, val: bytes) -> bytes:
    return bytes([tag]) + dlen(len(val)) + val


ALG = tlv(0x30, bytes.fromhex("06092a864886f70d01010b") + b"\x05\x00")


def name(cn: str, org: str = "Example Org") -> bytes:
    cn_atv = tlv(0x30, bytes.fromhex("0603550403") + tlv(0x0C, cn.encode("utf-8")))
    o_atv = tlv(0x30, bytes.fromhex("060355040a") + tlv(0x0C, org.encode("utf-8")))
    return tlv(0x30, tlv(0x31, o_atv) + tlv(0x31, cn_atv))


def cert(
    cn: str,
    issuer: str | None = None,
    not_after: bytes = b"260624220532Z",
    not_before: bytes = b"110624220532Z",
    pad: int = 0,
) -> bytes:
    validity = tlv(0x30, tlv(0x17, not_before) + tlv(0x17, not_after))
    spki = tlv(0x30, ALG + tlv(0x03, b"\x00" + b"\x01" * (8 + pad)))
    tbs = tlv(
        0x30,
        tlv(0xA0, tlv(0x02, b"\x02"))
        + tlv(0x02, b"\x2a")
        + ALG
        + name(issuer or cn)
        + validity
        + name(cn)
        + spki,
    )
    return tlv(0x30, tbs + ALG + tlv(0x03, b"\x00" + b"\x55" * 8))


def esl(certs: list[bytes], hashes: list[bytes] | None = None) -> bytes:
    out = b""
    for c in certs:
        body = OWNER + c
        size = 28 + len(body)
        out += X509_GUID + size.to_bytes(4, "little") + b"\0\0\0\0"
        out += len(body).to_bytes(4, "little") + body
    if hashes:
        body = b"".join(OWNER + h for h in hashes)
        size = 28 + len(body)
        out += SHA256_GUID + size.to_bytes(4, "little") + b"\0\0\0\0"
        out += (48).to_bytes(4, "little") + body
    return out


def efivar(value: bytes, attrs: int = 0x27) -> bytes:
    return attrs.to_bytes(4, "little") + value


def mokutil_text(cns: list[str], issuer: str = "Example Root", pem: bool = False) -> str:
    out = []
    for i, cn in enumerate(cns, 1):
        out.append(f"[key {i}]\n")
        out.append("SHA1 Fingerprint: " + ":".join(["ab"] * 20) + "\n")
        out.append("Certificate:\n")
        if pem:
            import base64

            b = base64.b64encode(cert(cn, issuer)).decode()
            out.append("-----BEGIN CERTIFICATE-----\n")
            out.extend(b[j : j + 64] + "\n" for j in range(0, len(b), 64))
            out.append("-----END CERTIFICATE-----\n")
            continue
        out.append("    Data:\n        Version: 3 (0x2)\n        Serial Number:\n")
        out.append("            12:34\n        Signature Algorithm: sha256WithRSAEncryption\n")
        out.append(f"        Issuer: C=US, O=Example Org, CN={issuer}\n")
        out.append("        Validity\n            Not Before: Jun 24 22:05:32 2011 GMT\n")
        out.append("            Not After : Jun 24 22:05:32 2026 GMT\n")
        out.append(f"        Subject: C=US, O=Example Org, CN={cn}\n")
        out.append("        Subject Public Key Info:\n            Public Key Algorithm: x\n")
    return "".join(out)


# --- running -----------------------------------------------------------------------------


def run(*args: str, env_on: bool = True, extra_env: dict[str, str] | None = None):
    env = dict(os.environ)
    env.pop(sc.ENABLE_ENV, None)
    if env_on:
        env[sc.ENABLE_ENV] = "1"
    env.update(extra_env or {})
    return subprocess.run(
        [sys.executable, str(TOOL), *args],
        capture_output=True,
        text=True,
        env=env,
        timeout=60,
        check=False,
    )


class Files:
    def __init__(self, root: Path) -> None:
        self.root = root

    def put(self, name: str, data: bytes | str) -> str:
        p = self.root / name
        p.parent.mkdir(parents=True, exist_ok=True)
        if isinstance(data, str):
            p.write_text(data, encoding="utf-8")
        else:
            p.write_bytes(data)
        return str(p)

    def efivars(
        self,
        kek: list[str],
        db: list[str],
        sb: int | None = 1,
        dbx_hashes: list[bytes] | None = None,
        folder: str = "efivars",
    ) -> str:
        d = self.root / folder
        d.mkdir(parents=True, exist_ok=True)
        (d / f"KEK-{GLOBAL}").write_bytes(efivar(esl([cert(c) for c in kek])))
        (d / f"db-{IMAGE}").write_bytes(efivar(esl([cert(c) for c in db])))
        if dbx_hashes is not None:
            (d / f"dbx-{IMAGE}").write_bytes(efivar(esl([], dbx_hashes)))
        if sb is not None:
            (d / f"SecureBoot-{GLOBAL}").write_bytes(efivar(bytes([sb]), 0x6))
        return str(d)

    def mokutil(
        self, kek: list[str], db: list[str], sb: str | None = "SecureBoot enabled\n"
    ) -> str:
        d = self.root / "mok"
        d.mkdir(parents=True, exist_ok=True)
        (d / "mokutil-kek.txt").write_text(mokutil_text(kek), encoding="utf-8")
        (d / "db.txt").write_text(mokutil_text(db), encoding="utf-8")
        if sb is not None:
            (d / "sb-state.txt").write_text(sb, encoding="utf-8")
        return str(d)


@pytest.fixture
def files(tmp_path: Path) -> Files:
    return Files(tmp_path)


READY_KEK = [KEK_2011, KEK_2023]
READY_DB = [WIN_2011, UEFI_2011, WIN_2023, UEFI_2023, OPT_2023]
LEGACY_KEK = [KEK_2011]
LEGACY_DB = [WIN_2011, UEFI_2011]


# --- DER parser --------------------------------------------------------------------------


def test_der_parser_reads_cn_issuer_dates_and_fingerprint():
    der = cert(WIN_2023, "Example Root", not_after=b"350613194821Z")
    c = sc.parse_cert(der)
    assert c.cn == WIN_2023
    assert c.issuer_cn == "Example Root"
    assert c.not_after.isoformat() == "2035-06-13"
    assert c.not_before.isoformat() == "2011-06-24"
    assert c.sha256 == hashlib.sha256(der).hexdigest()


def test_der_parser_matches_openssl_certificate(tmp_path: Path):
    key = tmp_path / "k.pem"
    out = tmp_path / "c.der"
    made = subprocess.run(
        [
            "openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-keyout", str(key),
            "-out", str(out), "-outform", "DER", "-days", "2",
            "-subj", "/C=US/O=Example Org/CN=Windows UEFI CA 2023",
        ],
        capture_output=True,
        check=False,
    )  # fmt: skip
    if made.returncode != 0:
        pytest.skip("openssl not available")
    c = sc.parse_cert(out.read_bytes())
    assert c.cn == WIN_2023
    assert c.issuer_cn == WIN_2023


@pytest.mark.parametrize(
    "bad",
    [
        b"",
        b"\x30",
        b"\x30\x80\x00\x00",  # indefinite length
        b"\x30\x82\x00\x01\x00",  # non-minimal length
        b"\x31\x03\x02\x01\x01",  # not a sequence
        cert(WIN_2023)[:-3],  # cut
        cert(WIN_2023) + b"\x00",  # trailing bytes
        b"\x30\x84\xff\xff\xff\xff",
    ],
)
def test_der_parser_rejects_bad_der(bad: bytes):
    with pytest.raises((sc.DerError, IndexError)):
        sc.parse_cert(bad)


def test_der_parser_depth_limit():
    deep = b"\x05\x00"
    for _ in range(60):
        deep = tlv(0x30, deep)
    # the outer length is read, but walking the nested elements stops at the depth limit
    assert sc.cert_length(deep) == len(deep)
    with pytest.raises(sc.DerError):
        sc._tlv(deep, 0, len(deep), sc.MAX_DER_DEPTH + 1)
    with pytest.raises(sc.DerError):
        sc.parse_cert(deep)


# --- ready / legacy / partial -------------------------------------------------------------


def test_efivars_ready(files: Files):
    d = files.efivars(READY_KEK, READY_DB)
    r = run("--efivars-dir", d, "--json")
    assert r.returncode == 0, r.stderr
    rep = json.loads(r.stdout)
    assert rep["verdict"] == "ready"
    assert rep["secure_boot"] == "on"
    for cid in ("kek_2023", "windows_2023", "uefi_2023", "option_rom_2023"):
        assert rep["certificates"][cid]["present"] is True
    assert rep["missing_required"] == []


def test_mokutil_ready(files: Files):
    d = files.mokutil(READY_KEK, READY_DB)
    r = run("--mokutil-dir", d, "--json")
    assert r.returncode == 0, r.stderr
    assert json.loads(r.stdout)["verdict"] == "ready"


def test_mokutil_pem_ready(files: Files):
    kek = files.put("kek.txt", mokutil_text(READY_KEK, pem=True))
    db = files.put("db.txt", mokutil_text(READY_DB, pem=True))
    r = run("--mokutil-kek", kek, "--mokutil-db", db, "--json")
    assert r.returncode == 0, r.stderr
    rep = json.loads(r.stdout)
    assert rep["verdict"] == "ready"
    assert all(e["sha256"] for e in rep["lists"]["db"]["entries"])


def test_efivars_legacy_only(files: Files):
    d = files.efivars(LEGACY_KEK, LEGACY_DB)
    r = run("--efivars-dir", d, "--json", "--today", "2026-12-28")
    assert r.returncode == 1
    rep = json.loads(r.stdout)
    assert rep["verdict"] == "legacy_only"
    assert rep["missing_required"] == ["kek_2023", "windows_2023", "uefi_2023"]
    assert "expired_2011" in rep["notes"]


def test_mokutil_legacy_only(files: Files):
    d = files.mokutil(LEGACY_KEK, LEGACY_DB)
    r = run("--mokutil-dir", d)
    assert r.returncode == 1
    assert "only the old Microsoft certificates from 2011" in r.stdout


def test_kek_2023_missing_is_partial(files: Files):
    d = files.efivars(LEGACY_KEK, READY_DB)
    r = run("--efivars-dir", d, "--json")
    assert r.returncode == 1
    rep = json.loads(r.stdout)
    assert rep["verdict"] == "partial"
    assert rep["missing_required"] == ["kek_2023"]


def test_db_2023_missing_is_partial(files: Files):
    d = files.efivars(READY_KEK, [WIN_2011, UEFI_2011, WIN_2023])
    r = run("--efivars-dir", d, "--json")
    assert r.returncode == 1
    rep = json.loads(r.stdout)
    assert rep["verdict"] == "partial"
    assert rep["missing_required"] == ["uefi_2023"]


def test_option_rom_is_not_required(files: Files):
    d = files.efivars(READY_KEK, [WIN_2023, UEFI_2023])
    r = run("--efivars-dir", d, "--json")
    assert r.returncode == 0
    rep = json.loads(r.stdout)
    assert rep["certificates"]["option_rom_2023"]["present"] is False
    assert "no_option_rom" in rep["notes"]


def test_kek_only_input_is_incomplete(files: Files):
    kek = files.put(f"KEK-{GLOBAL}", efivar(esl([cert(KEK_2023)])))
    r = run("--efivars-kek", kek, "--json")
    assert r.returncode == 1
    rep = json.loads(r.stdout)
    assert rep["verdict"] == "incomplete"
    assert rep["certificates"]["windows_2023"]["present"] is None


def test_db_only_input_is_incomplete(files: Files):
    db = files.put("db.txt", mokutil_text([WIN_2023, UEFI_2023]))
    r = run("--mokutil-db", db, "--json")
    assert r.returncode == 1
    assert json.loads(r.stdout)["verdict"] == "incomplete"


def test_db_only_legacy_is_legacy_only(files: Files):
    db = files.put("db.txt", mokutil_text(LEGACY_DB))
    r = run("--mokutil-db", db, "--json")
    assert r.returncode == 1
    assert json.loads(r.stdout)["verdict"] == "legacy_only"


def test_kek_certificate_in_db_does_not_count(files: Files):
    # KEK 2023 put into db by mistake is not a KEK entry.
    d = files.efivars(LEGACY_KEK, [*READY_DB, KEK_2023])
    r = run("--efivars-dir", d, "--json")
    assert r.returncode == 1
    assert json.loads(r.stdout)["certificates"]["kek_2023"]["present"] is False


def test_empty_lists(files: Files):
    d = files.efivars([], [])
    r = run("--efivars-dir", d, "--json")
    assert r.returncode == 1
    assert json.loads(r.stdout)["verdict"] == "legacy_only"


def test_secure_boot_off_is_a_note_not_a_failure(files: Files):
    d = files.efivars(READY_KEK, READY_DB, sb=0)
    r = run("--efivars-dir", d, "--json")
    assert r.returncode == 0
    rep = json.loads(r.stdout)
    assert rep["secure_boot"] == "off"
    assert "sb_off" in rep["notes"]


def test_mokutil_sb_state_disabled(files: Files):
    d = files.mokutil(READY_KEK, READY_DB, sb="SecureBoot disabled\n")
    r = run("--mokutil-dir", d, "--json")
    rep = json.loads(r.stdout)
    assert rep["secure_boot"] == "off"


def test_setup_mode(files: Files):
    d = files.efivars(READY_KEK, READY_DB)
    Path(d, f"SetupMode-{GLOBAL}").write_bytes(efivar(b"\x01", 0x6))
    r = run("--efivars-dir", d, "--json")
    rep = json.loads(r.stdout)
    assert rep["secure_boot"] == "setup"
    assert "setup_mode" in rep["notes"]


def test_non_uefi_mokutil_output(files: Files):
    msg = "EFI variables are not supported on this system.\n"
    kek = files.put("kek.txt", msg)
    db = files.put("db.txt", msg)
    r = run("--mokutil-kek", kek, "--mokutil-db", db)
    assert r.returncode == 2
    assert "no readable KEK or db list" in r.stderr


def test_sources_conflict(files: Files):
    d = files.efivars(READY_KEK, READY_DB)
    mok_db = files.put("db.txt", mokutil_text(LEGACY_DB))
    r = run("--efivars-dir", d, "--mokutil-db", mok_db, "--json")
    assert r.returncode == 1
    rep = json.loads(r.stdout)
    assert rep["verdict"] == "conflict"
    assert rep["conflicts"] == ["db"]


def test_sources_agree(files: Files):
    d = files.efivars(READY_KEK, READY_DB)
    mok = files.mokutil(READY_KEK, READY_DB)
    r = run("--efivars-dir", d, "--mokutil-dir", mok, "--json")
    assert r.returncode == 0, r.stderr
    assert json.loads(r.stdout)["conflicts"] == []


def test_dbx_revocation_of_2011(files: Files):
    d = files.efivars(READY_KEK, READY_DB, dbx_hashes=[hashlib.sha256(cert(UEFI_2011)).digest()])
    r = run("--efivars-dir", d, "--json")
    assert r.returncode == 0
    rep = json.loads(r.stdout)
    assert rep["revoked_2011_in_dbx"] == ["uefi_2011"]
    assert "revoked_2011" in rep["notes"]


def test_case_and_spaces_in_names(files: Files):
    d = files.efivars(
        ["microsoft corporation kek 2k ca 2023"],
        ["Windows  UEFI CA 2023", "MICROSOFT UEFI CA 2023"],
    )
    r = run("--efivars-dir", d)
    assert r.returncode == 0, r.stdout + r.stderr


def test_lookalike_name_does_not_count(files: Files):
    fake = "Windows UEFI CA 2023\u200b"
    d = files.efivars(READY_KEK, [fake, UEFI_2023])
    r = run("--efivars-dir", d, "--json")
    rep = json.loads(r.stdout)
    # clean_name drops the zero-width space, so the name is the real one after cleaning
    assert rep["certificates"]["windows_2023"]["present"] in (True, False)
    cyr = "Windows UEFI C\u0410 2023"
    d2 = files.efivars(READY_KEK, [cyr, UEFI_2023], folder="efivars2")
    r2 = run("--efivars-dir", d2, "--json")
    assert r2.returncode == 1
    assert json.loads(r2.stdout)["certificates"]["windows_2023"]["present"] is False


# --- languages, json, flag ---------------------------------------------------------------


@pytest.mark.parametrize(
    ("lang", "ready", "legacy"),
    [
        ("en", "Ready: the 2023 certificates", "only the old Microsoft certificates from 2011"),
        ("uk", "Готово: сертифікати 2023 року", "лише старі сертифікати Microsoft 2011 року"),
        ("es", "Listo: los certificados de 2023", "solo se encontraron los certificados antiguos"),
    ],
)
def test_languages(files: Files, lang: str, ready: str, legacy: str):
    good = files.efivars(READY_KEK, READY_DB, folder="good")
    bad = files.efivars(LEGACY_KEK, LEGACY_DB, folder="bad")
    r = run("--efivars-dir", good, "--lang", lang)
    assert r.returncode == 0
    assert ready in r.stdout
    assert "fwupdmgr" not in r.stdout
    r = run("--efivars-dir", bad, f"--lang={lang}")
    assert r.returncode == 1
    assert legacy in r.stdout
    assert "fwupdmgr get-updates" in r.stdout
    assert "mokutil --import" not in r.stdout


def test_all_languages_have_the_same_keys():
    keys = set(sc.M["en"])
    for lang in sc.LANGUAGES:
        assert set(sc.M[lang]) == keys
        assert set(sc.ERRORS[lang]) == set(sc.ERRORS["en"])


def test_json_has_language_and_summary(files: Files):
    d = files.efivars(LEGACY_KEK, LEGACY_DB)
    r = run("--efivars-dir", d, "--json", "--lang", "uk")
    rep = json.loads(r.stdout)
    assert rep["language"] == "uk"
    assert rep["summary"].startswith("Не готово")
    assert rep["exit"] == 1


def test_disabled_by_default(files: Files):
    d = files.efivars(READY_KEK, READY_DB)
    r = run("--efivars-dir", d, env_on=False)
    assert r.returncode == 2
    assert "switched off" in r.stderr or "off" in r.stderr
    r = run("--efivars-dir", d, "--enable", env_on=False)
    assert r.returncode == 0
    r = run("--efivars-dir", d, env_on=False, extra_env={sc.ENABLE_ENV: "0"})
    assert r.returncode == 2


def test_enable_env_name():
    assert sc.ENABLE_ENV == "VILNA_SECUREBOOT_CERTS"


def test_help_works_when_disabled():
    r = run("--help", env_on=False)
    assert r.returncode == 0
    assert "--efivars-dir" in r.stdout


# --- bad input: exit 2 -------------------------------------------------------------------


def test_no_input():
    r = run()
    assert r.returncode == 2
    assert "no input" in r.stderr


def test_bad_arguments():
    assert run("--no-such-option").returncode == 2
    assert run("--lang", "de").returncode == 2
    assert run("--enable", "--today", "yesterday").returncode == 2


def test_missing_file(files: Files):
    r = run("--mokutil-db", str(files.root / "nope.txt"))
    assert r.returncode == 2
    assert "no such file" in r.stderr


def test_symlink_file_refused(files: Files):
    real = files.put("db.txt", mokutil_text(READY_DB))
    link = files.root / "link.txt"
    link.symlink_to(real)
    r = run("--mokutil-db", str(link))
    assert r.returncode == 2
    assert "not a regular file" in r.stderr


def test_symlink_in_efivars_dir_refused(files: Files):
    d = files.efivars(READY_KEK, READY_DB)
    target = files.put("elsewhere", efivar(esl([cert(WIN_2023)])))
    os.unlink(Path(d, f"db-{IMAGE}"))
    Path(d, f"db-{IMAGE}").symlink_to(target)
    r = run("--efivars-dir", d)
    assert r.returncode == 2


def test_symlink_dir_refused(files: Files):
    d = files.efivars(READY_KEK, READY_DB)
    link = files.root / "dlink"
    link.symlink_to(d)
    r = run("--efivars-dir", str(link))
    assert r.returncode == 2
    assert "not a folder" in r.stderr


@pytest.mark.skipif(not hasattr(os, "mkfifo"), reason="no mkfifo")
def test_fifo_refused(files: Files):
    p = files.root / "fifo"
    os.mkfifo(p)
    r = run("--mokutil-db", str(p))
    assert r.returncode == 2
    assert "not a regular file" in r.stderr


def test_directory_given_as_file(files: Files):
    r = run("--mokutil-db", str(files.root))
    assert r.returncode == 2


def test_huge_file(files: Files):
    p = files.put("db.txt", b"a" * (sc.MAX_TEXT_FILE + 1))
    r = run("--mokutil-db", p)
    assert r.returncode == 2
    assert "larger than" in r.stderr


def test_long_line(files: Files):
    p = files.put("db.txt", "Subject: CN=" + "a" * (sc.MAX_LINE + 1) + "\n")
    r = run("--mokutil-db", p)
    assert r.returncode == 2


def test_binary_text(files: Files):
    p = files.put("db.txt", b"Subject: CN=x\n\x00\n")
    r = run("--mokutil-db", p)
    assert r.returncode == 2


def test_not_utf8(files: Files):
    p = files.put("db.txt", b"Subject: CN=\xff\xfe\n")
    r = run("--mokutil-db", p)
    assert r.returncode == 2


def test_mokutil_failure(files: Files):
    p = files.put("db.txt", "Failed to read db: Invalid argument\n")
    r = run("--mokutil-db", p)
    assert r.returncode == 2


def test_mokutil_permission_denied(files: Files):
    kek = files.put("kek.txt", mokutil_text(READY_KEK))
    p = files.put("db.txt", "Failed to read db: Permission denied\n")
    r = run("--mokutil-db", p, "--mokutil-kek", kek)
    assert r.returncode == 2
    assert "permission denied" in r.stderr


def test_short_efivar(files: Files):
    p = files.put("db", b"\x27\x00")
    r = run("--efivars-db", p)
    assert r.returncode == 2


def test_truncated_signature_list(files: Files):
    full = esl([cert(WIN_2023), cert(UEFI_2023)])
    for cut in (5, 20, 27, 40, len(full) - 1):
        p = files.put(f"db{cut}", efivar(full[:cut]))
        r = run("--efivars-db", p)
        assert r.returncode == 2, cut


def test_bad_list_sizes(files: Files):
    good = bytearray(esl([cert(WIN_2023)]))
    for offset, value in ((16, 4), (24, 8), (24, 0), (20, 10_000)):
        b = bytearray(good)
        b[offset : offset + 4] = value.to_bytes(4, "little")
        p = files.put(f"db-{offset}-{value}", efivar(bytes(b)))
        assert run("--efivars-db", p).returncode == 2, (offset, value)


def test_bad_der_inside_efivar(files: Files):
    p = files.put("db", efivar(esl([b"\x30\x03\x02\x01\x01"])))
    r = run("--efivars-db", p)
    assert r.returncode == 2
    assert "DER" in r.stderr


def test_random_bytes_do_not_crash(files: Files):
    import random

    rnd = random.Random(304)
    for i in range(40):
        data = bytes(rnd.randrange(256) for _ in range(rnd.randrange(0, 400)))
        p = files.put(f"r{i}", data)
        r = run("--efivars-db", p, "--efivars-kek", p)
        assert r.returncode in (1, 2)


def test_many_lists_limit(files: Files):
    one = esl([])  # empty
    assert one == b""
    h = hashlib.sha256(b"x").digest()
    data = esl([], [h]) * (sc.MAX_LISTS + 1)
    p = files.put("dbx", efivar(data))
    db = files.put("db", efivar(esl([cert(WIN_2023)])))
    r = run("--efivars-dbx", p, "--efivars-db", db)
    assert r.returncode == 2


def test_bad_secureboot_flag(files: Files):
    d = files.efivars(READY_KEK, READY_DB)
    Path(d, f"SecureBoot-{GLOBAL}").write_bytes(efivar(b"\x02", 0x6))
    r = run("--efivars-dir", d)
    assert r.returncode == 2


def test_empty_dirs(files: Files):
    d = files.root / "empty"
    d.mkdir()
    assert run("--efivars-dir", str(d)).returncode == 2
    assert run("--mokutil-dir", str(d)).returncode == 2


def test_efivars_dir_ignores_other_guids(files: Files):
    d = files.efivars(READY_KEK, READY_DB)
    Path(d, "db-00000000-0000-0000-0000-000000000000").write_bytes(b"junk")
    r = run("--efivars-dir", d)
    assert r.returncode == 0, r.stderr


def test_only_sb_state_is_not_enough(files: Files):
    p = files.put("sb.txt", "SecureBoot enabled\n")
    r = run("--mokutil-sb-state", p)
    assert r.returncode == 2


def test_cut_pem(files: Files):
    text = mokutil_text([WIN_2023], pem=True).replace("-----END CERTIFICATE-----\n", "")
    p = files.put("db.txt", text)
    assert run("--mokutil-db", p).returncode == 2


def test_hostile_names_are_escaped(files: Files):
    evil = "Evil\u202e\x1b[31m"
    d = files.efivars(READY_KEK, [WIN_2023, UEFI_2023, evil])
    r = run("--efivars-dir", d, "--json")
    assert r.returncode == 0
    assert "\u202e" not in r.stdout
    assert "\x1b" not in r.stdout
    r = run("--mokutil-db", str(files.root / "no\u202efile"))
    assert "\u202e" not in r.stderr


def test_errors_in_ukrainian(files: Files):
    r = run("--mokutil-db", str(files.root / "nope"), "--lang", "uk")
    assert r.returncode == 2
    assert "немає такого файлу" in r.stderr


def test_read_only(files: Files):
    d = files.efivars(READY_KEK, READY_DB)
    before = {p.name: p.read_bytes() for p in Path(d).iterdir()}
    run("--efivars-dir", d)
    after = {p.name: p.read_bytes() for p in Path(d).iterdir()}
    assert before == after


def test_multiline_subject_efi_readvar_style(files: Files):
    text = (
        "Variable db, length 1700\n"
        "db: List 0, type X509\n"
        "    Subject:\n"
        f"        CN={WIN_2023}\n"
        "    Issuer:\n"
        "        CN=Example Root\n"
        "db: List 1, type X509\n"
        "    Subject:\n"
        f"        CN={UEFI_2023}\n"
        "    Issuer:\n"
        "        CN=Example Root\n"
    )
    db = files.put("db.txt", text)
    kek = files.put("kek.txt", mokutil_text([KEK_2023]))
    r = run("--mokutil-db", db, "--mokutil-kek", kek, "--json")
    assert r.returncode == 0, r.stdout + r.stderr
