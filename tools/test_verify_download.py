#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Tests of tools/verify_download.py (D305): SHA-256 given directly, SHA256SUMS files in the
sha256sum format, JSON and TOML manifests, streaming of large files, the messages in uk, en
and es with the note about signatures, --json, the flag VILNA_VERIFY_DOWNLOAD, exit codes
0/1/2 and hostile input (symbolic links, FIFOs, folders, oversized, deep, not UTF-8,
path traversal, duplicate entries).

Every file is made up here, in a temporary folder. Nothing uses the network or root.
"""

from __future__ import annotations

import hashlib
import json
import os
import subprocess
import sys
import tracemalloc
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent
TOOL = HERE / "verify_download.py"
REPO = HERE.parent
sys.path.insert(0, str(HERE))

import verify_download as vd  # noqa: E402

ENABLE_ENV = "VILNA_VERIFY_DOWNLOAD"
IMAGE = b"Vilna test image, not a real ISO\n" * 100
NAME = "Vilna-Live-0.0.0-test-x86_64.iso"
DIGEST = hashlib.sha256(IMAGE).hexdigest()
OTHER = hashlib.sha256(b"something else").hexdigest()


@pytest.fixture
def work(tmp_path: Path) -> Path:
    (tmp_path / NAME).write_bytes(IMAGE)
    return tmp_path


def run(*args: object, flag: str | None = "1", enable: bool = True) -> subprocess.CompletedProcess:
    env = dict(os.environ)
    env.pop(ENABLE_ENV, None)
    if flag is not None:
        env[ENABLE_ENV] = flag
    cmd = [sys.executable, str(TOOL)]
    if enable:
        cmd.append("--enable")
    cmd += [str(a) for a in args]
    return subprocess.run(cmd, capture_output=True, text=True, env=env, timeout=120, check=False)


def put(folder: Path, name: str, text: str | bytes) -> Path:
    path = folder / name
    if isinstance(text, bytes):
        path.write_bytes(text)
    else:
        path.write_text(text, encoding="utf-8")
    return path


def out_json(proc: subprocess.CompletedProcess) -> dict:
    return json.loads(proc.stdout)


# --- direct SHA-256 ----------------------------------------------------------------------


def test_direct_sha256_ok(work: Path) -> None:
    r = run(work / NAME, "--sha256", DIGEST)
    assert r.returncode == 0, r.stderr
    assert r.stdout.startswith("OK:")


def test_direct_sha256_uppercase_ok(work: Path) -> None:
    assert run(work / NAME, "--sha256", DIGEST.upper()).returncode == 0


def test_direct_sha256_mismatch(work: Path) -> None:
    r = run(work / NAME, "--sha256", OTHER)
    assert r.returncode == 1
    assert "MISMATCH" in r.stdout
    assert "download it again" in r.stdout


@pytest.mark.parametrize("bad", ["", "abc", DIGEST[:-1], DIGEST + "0", "g" * 64, DIGEST[:32]])
def test_direct_sha256_bad_value_is_exit_2(work: Path, bad: str) -> None:
    r = run(work / NAME, "--sha256", bad)
    assert r.returncode == 2


def test_empty_image_ok(work: Path) -> None:
    empty = put(work, "empty.iso", b"")
    assert run(empty, "--sha256", hashlib.sha256(b"").hexdigest()).returncode == 0


# --- SHA256SUMS --------------------------------------------------------------------------


def test_sums_two_spaces_ok(work: Path) -> None:
    sums = put(work, "SHA256SUMS", f"{DIGEST}  {NAME}\n")
    r = run(work / NAME, "--sums", sums)
    assert r.returncode == 0, r.stdout + r.stderr


def test_sums_binary_star_ok(work: Path) -> None:
    sums = put(work, "SHA256SUMS", f"{OTHER}  other.iso\n{DIGEST} *{NAME}\n")
    assert run(work / NAME, sums).returncode == 0


def test_sums_crlf_ok(work: Path) -> None:
    sums = put(work, "SHA256SUMS", f"{DIGEST}  {NAME}\r\n")
    assert run(work / NAME, sums).returncode == 0


def test_sums_bsd_style_ok(work: Path) -> None:
    sums = put(work, "SHA256SUMS", f"SHA256 ({NAME}) = {DIGEST}\n")
    assert run(work / NAME, sums).returncode == 0


def test_sums_bare_hash_ok(work: Path) -> None:
    sums = put(work, f"{NAME}.sha256", f"{DIGEST}\n")
    assert run(work / NAME, sums).returncode == 0


def test_sums_escaped_name_ok(work: Path) -> None:
    odd = "Vilna\\test.iso"
    put(work, odd, IMAGE)
    sums = put(work, "SHA256SUMS", f"\\{DIGEST}  Vilna\\\\test.iso\n")
    assert run(work / odd, sums).returncode == 0


def test_sums_mismatch(work: Path) -> None:
    sums = put(work, "SHA256SUMS", f"{OTHER}  {NAME}\n")
    r = run(work / NAME, sums, "--json")
    assert r.returncode == 1
    data = out_json(r)
    assert data["status"] == "mismatch"
    assert data["expected_sha256"] == OTHER
    assert data["actual_sha256"] == DIGEST


def test_sums_changed_image_mismatch(work: Path) -> None:
    sums = put(work, "SHA256SUMS", f"{DIGEST}  {NAME}\n")
    with open(work / NAME, "ab") as f:
        f.write(b"x")
    assert run(work / NAME, sums).returncode == 1


def test_sums_not_listed(work: Path) -> None:
    sums = put(work, "SHA256SUMS", f"{DIGEST}  another.iso\n")
    r = run(work / NAME, sums, "--json")
    assert r.returncode == 1
    data = out_json(r)
    assert data["status"] == "not_found"
    assert data["listed"] == ["another.iso"]
    assert "NOT FOUND" in data["message"]


def test_sums_name_option(work: Path) -> None:
    renamed = work / "download.iso"
    (work / NAME).rename(renamed)
    sums = put(work, "SHA256SUMS", f"{DIGEST}  {NAME}\n")
    assert run(renamed, sums).returncode == 1
    assert run(renamed, sums, "--name", NAME).returncode == 0


def test_sums_invalid_entry_for_image(work: Path) -> None:
    sums = put(work, "SHA256SUMS", f"not-a-hash  {NAME}\n{OTHER}  other.iso\n")
    r = run(work / NAME, sums, "--json")
    assert r.returncode == 1
    assert out_json(r)["status"] == "invalid_entry"


def test_sums_short_hash_is_invalid_entry(work: Path) -> None:
    sums = put(work, "SHA256SUMS", f"{DIGEST[:-1]}  {NAME}\n")
    r = run(work / NAME, sums, "--json")
    assert r.returncode == 1
    assert out_json(r)["status"] == "invalid_entry"


def test_sums_duplicate_entry_exit_2(work: Path) -> None:
    sums = put(work, "SHA256SUMS", f"{DIGEST}  {NAME}\n{OTHER}  {NAME}\n")
    r = run(work / NAME, sums)
    assert r.returncode == 2
    assert "twice" in r.stderr


@pytest.mark.parametrize(
    "listed",
    ["../" + NAME, "/etc/" + NAME, "dir/" + NAME, "..", "."],
)
def test_sums_path_traversal_exit_2(work: Path, listed: str) -> None:
    sums = put(work, "SHA256SUMS", f"{DIGEST}  {listed}\n")
    r = run(work / NAME, sums)
    assert r.returncode == 2
    assert "unsafe" in r.stderr


def test_sums_empty_exit_2(work: Path) -> None:
    sums = put(work, "SHA256SUMS", "\n\n")
    assert run(work / NAME, sums).returncode == 2


def test_sums_not_utf8_exit_2(work: Path) -> None:
    sums = put(work, "SHA256SUMS", b"\xff\xfe" + DIGEST.encode() + b"  x.iso\n")
    r = run(work / NAME, sums)
    assert r.returncode == 2
    assert "UTF-8" in r.stderr


def test_sums_nul_exit_2(work: Path) -> None:
    sums = put(work, "SHA256SUMS", DIGEST.encode() + b"  x\x00.iso\n")
    assert run(work / NAME, sums).returncode == 2


def test_sums_long_line_exit_2(work: Path) -> None:
    sums = put(work, "SHA256SUMS", f"{DIGEST}  " + "a" * 5000 + "\n")
    r = run(work / NAME, sums)
    assert r.returncode == 2
    assert "longer" in r.stderr


def test_sums_too_many_entries_exit_2(work: Path) -> None:
    body = "".join(f"{DIGEST}  f{i}.iso\n" for i in range(vd.MAX_ENTRIES + 1))
    sums = put(work, "SHA256SUMS", body)
    assert run(work / NAME, sums).returncode == 2


def test_sums_oversized_exit_2(work: Path) -> None:
    sums = put(work, "SHA256SUMS", b"#" * (vd.MAX_LIST_FILE + 1))
    r = run(work / NAME, sums)
    assert r.returncode == 2
    assert "larger" in r.stderr


def test_real_sha256sum_output(work: Path) -> None:
    proc = subprocess.run(
        ["sha256sum", NAME], cwd=work, capture_output=True, text=True, check=False
    )
    if proc.returncode != 0:
        pytest.skip("sha256sum not available")
    sums = put(work, "SHA256SUMS", proc.stdout)
    assert run(work / NAME, sums).returncode == 0


# --- JSON and TOML manifests -------------------------------------------------------------


def test_json_files_list_ok(work: Path) -> None:
    m = put(
        work,
        "manifest.json",
        json.dumps({"files": [{"file": NAME, "sha256": DIGEST, "size": len(IMAGE)}]}),
    )
    r = run(work / NAME, "--manifest", m, "--json")
    assert r.returncode == 0, r.stdout + r.stderr
    data = out_json(r)
    assert data["source"] == "json"
    assert data["expected_size"] == len(IMAGE)


def test_json_top_level_list_ok(work: Path) -> None:
    m = put(work, "m.json", json.dumps([{"filename": NAME, "sha256": DIGEST}]))
    assert run(work / NAME, m).returncode == 0


def test_json_single_object_ok(work: Path) -> None:
    m = put(work, "m.json", json.dumps({"name": NAME, "sha256": DIGEST}))
    assert run(work / NAME, m).returncode == 0


def test_json_mapping_ok(work: Path) -> None:
    m = put(work, "m.json", json.dumps({NAME: DIGEST, "other.iso": OTHER}))
    assert run(work / NAME, m).returncode == 0


def test_json_mapping_of_tables_ok(work: Path) -> None:
    m = put(work, "m.json", json.dumps({NAME: {"sha256": DIGEST, "size": len(IMAGE)}}))
    assert run(work / NAME, m).returncode == 0


def test_json_without_name_ok(work: Path) -> None:
    m = put(work, "m.json", json.dumps({"sha256": DIGEST}))
    assert run(work / NAME, m).returncode == 0


def test_json_mismatch(work: Path) -> None:
    m = put(work, "m.json", json.dumps({"files": [{"file": NAME, "sha256": OTHER}]}))
    assert run(work / NAME, m).returncode == 1


def test_json_size_mismatch(work: Path) -> None:
    m = put(work, "m.json", json.dumps({"files": [{"file": NAME, "sha256": DIGEST, "size": 5}]}))
    r = run(work / NAME, m, "--json")
    assert r.returncode == 1
    data = out_json(r)
    assert data["status"] == "size_mismatch"
    assert data["expected_size"] == 5
    assert data["actual_size"] == len(IMAGE)
    assert "SIZE MISMATCH" in data["message"]


def test_json_not_listed(work: Path) -> None:
    m = put(work, "m.json", json.dumps({"files": [{"file": "other.iso", "sha256": DIGEST}]}))
    r = run(work / NAME, m, "--json")
    assert r.returncode == 1
    assert out_json(r)["status"] == "not_found"


def test_json_invalid_sha256_entry(work: Path) -> None:
    m = put(work, "m.json", json.dumps({"files": [{"file": NAME, "sha256": "xyz"}]}))
    r = run(work / NAME, m, "--json")
    assert r.returncode == 1
    assert out_json(r)["status"] == "invalid_entry"


def test_json_missing_sha256_entry(work: Path) -> None:
    m = put(work, "m.json", json.dumps({"files": [{"file": NAME}]}))
    r = run(work / NAME, m, "--json")
    assert r.returncode == 1
    assert out_json(r)["status"] == "invalid_entry"


def test_json_duplicate_entry_exit_2(work: Path) -> None:
    m = put(
        work,
        "m.json",
        json.dumps({"files": [{"file": NAME, "sha256": DIGEST}, {"file": NAME, "sha256": OTHER}]}),
    )
    r = run(work / NAME, m)
    assert r.returncode == 2
    assert "twice" in r.stderr


def test_json_duplicate_key_exit_2(work: Path) -> None:
    m = put(work, "m.json", '{"sha256": "' + DIGEST + '", "sha256": "' + OTHER + '"}')
    r = run(work / NAME, m)
    assert r.returncode == 2
    assert "twice" in r.stderr


def test_json_path_traversal_exit_2(work: Path) -> None:
    m = put(work, "m.json", json.dumps({"files": [{"file": "../../" + NAME, "sha256": DIGEST}]}))
    assert run(work / NAME, m).returncode == 2


@pytest.mark.parametrize("text", ["{", '{"files": [}', "not json", ""])
def test_json_bad_syntax_exit_2(work: Path, text: str) -> None:
    m = put(work, "m.json", text)
    assert run(work / NAME, m).returncode == 2


def test_json_deep_exit_2(work: Path) -> None:
    m = put(work, "m.json", "[" * 5000 + "]" * 5000)
    r = run(work / NAME, m)
    assert r.returncode == 2
    assert "nested" in r.stderr


def test_json_brackets_inside_strings_are_not_depth(work: Path) -> None:
    m = put(
        work, "m.json", json.dumps({"files": [{"file": NAME, "sha256": DIGEST, "note": "[" * 100}]})
    )
    assert run(work / NAME, m).returncode == 0


@pytest.mark.parametrize("size", ["big", -1, True, 1.5])
def test_json_bad_size_exit_2(work: Path, size: object) -> None:
    m = put(work, "m.json", json.dumps({"file": NAME, "sha256": DIGEST, "size": size}))
    assert run(work / NAME, m).returncode == 2


def test_json_bom_ok(work: Path) -> None:
    m = put(work, "m.json", b"\xef\xbb\xbf" + json.dumps({"sha256": DIGEST}).encode())
    assert run(work / NAME, m).returncode == 0


def test_toml_bundle_ok(work: Path) -> None:
    m = put(
        work,
        "manifest.toml",
        f'[[bundle]]\nfile = "{NAME}"\nsha256 = "{DIGEST}"\n\n'
        f'[[bundle]]\nfile = "other.iso"\nsha256 = "{OTHER}"\n',
    )
    r = run(work / NAME, "--manifest", m, "--json")
    assert r.returncode == 0, r.stdout + r.stderr
    assert out_json(r)["source"] == "toml"


def test_toml_files_array_with_size_ok(work: Path) -> None:
    m = put(
        work,
        "m.toml",
        f'[[files]]\nfilename = "{NAME}"\nsha256 = "{DIGEST}"\nsize = {len(IMAGE)}\n',
    )
    assert run(work / NAME, m).returncode == 0


def test_toml_top_level_ok(work: Path) -> None:
    m = put(work, "release.toml", f'build = "7.2"\nsha256 = "{DIGEST}"\n')
    assert run(work / NAME, m).returncode == 0


def test_toml_size_mismatch(work: Path) -> None:
    m = put(work, "m.toml", f'file = "{NAME}"\nsha256 = "{DIGEST}"\nsize = 1\n')
    r = run(work / NAME, m, "--json")
    assert r.returncode == 1
    assert out_json(r)["status"] == "size_mismatch"


def test_toml_bad_syntax_exit_2(work: Path) -> None:
    m = put(work, "m.toml", "file = \n")
    r = run(work / NAME, m)
    assert r.returncode == 2
    assert "TOML" in r.stderr


def test_toml_duplicate_key_exit_2(work: Path) -> None:
    m = put(work, "m.toml", f'sha256 = "{DIGEST}"\nsha256 = "{OTHER}"\n')
    assert run(work / NAME, m).returncode == 2


def test_toml_deep_exit_2(work: Path) -> None:
    m = put(work, "m.toml", "a = " + "[" * 200 + "]" * 200 + "\n")
    assert run(work / NAME, m).returncode == 2


def test_repo_tinta_bundles_format(work: Path) -> None:
    bundles = REPO / "image" / "tinta-bundles.toml"
    if not bundles.exists():
        pytest.skip("image/tinta-bundles.toml not in this checkout")
    fake = put(work, "tinta-texto-0.15.1-linux-x86_64.flatpak", b"x")
    r = run(fake, bundles, "--json")
    assert r.returncode == 1
    data = out_json(r)
    assert data["status"] == "mismatch"
    assert data["expected_sha256"] == (
        "baf7fba10921c4dce14d19c8c101ba526ffd5fefa8c6fb6849bb96c4ddaf729f"
    )


# --- streaming ---------------------------------------------------------------------------


def test_large_file_is_read_in_chunks(work: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    big = work / "big.iso"
    block = os.urandom(vd.CHUNK)
    with open(big, "wb") as f:
        for _ in range(12):
            f.write(block)
    digest = hashlib.sha256(block * 12).hexdigest()
    sizes: list[int] = []
    real_read = os.read

    def spy(fd: int, n: int) -> bytes:
        sizes.append(n)
        data = real_read(fd, n)
        assert len(data) <= vd.CHUNK
        return data

    def no_read_bytes(self: Path) -> bytes:
        raise AssertionError("read_bytes must not be used")

    monkeypatch.setattr(vd.os, "read", spy)
    monkeypatch.setattr(Path, "read_bytes", no_read_bytes)
    tracemalloc.start()
    got, size = vd.hash_stream(str(big))
    _current, peak = tracemalloc.get_traced_memory()
    tracemalloc.stop()
    assert got == digest
    assert size == 12 * vd.CHUNK
    assert len(sizes) >= 12
    assert max(sizes) <= vd.CHUNK
    assert peak < 6 * vd.CHUNK


def test_large_file_cli(work: Path) -> None:
    big = work / "big.iso"
    with open(big, "wb") as f:
        for i in range(20):
            f.write(bytes([i]) * vd.CHUNK)
    digest = hashlib.sha256(b"".join(bytes([i]) * vd.CHUNK for i in range(20))).hexdigest()
    sums = put(work, "SHA256SUMS", f"{digest}  big.iso\n")
    assert run(big, sums).returncode == 0
    with open(big, "r+b") as f:
        f.seek(15 * vd.CHUNK + 7)
        f.write(b"\xff")
    assert run(big, sums).returncode == 1


def test_image_is_never_read_whole() -> None:
    source = TOOL.read_text(encoding="utf-8")
    assert "read_bytes" not in source
    assert ".read()" not in source


# --- languages, signature note, json -----------------------------------------------------


WORDS = {
    "en": {"ok": "OK:", "bad": "MISMATCH", "sig": "About signatures", "nf": "NOT FOUND"},
    "uk": {"ok": "ГАРАЗД", "bad": "НЕ ЗБІГАЄТЬСЯ", "sig": "Про підписи", "nf": "НЕ ЗНАЙДЕНО"},
    "es": {
        "ok": "CORRECTO",
        "bad": "NO COINCIDE",
        "sig": "Sobre las firmas",
        "nf": "NO ENCONTRADO",
    },
}


@pytest.mark.parametrize("lang", ["uk", "en", "es"])
def test_language_ok_and_signature_note(work: Path, lang: str) -> None:
    r = run(work / NAME, "--sha256", DIGEST, "--lang", lang)
    assert r.returncode == 0
    assert WORDS[lang]["ok"] in r.stdout
    assert WORDS[lang]["sig"] in r.stdout
    assert "gpg --verify SHA256SUMS.asc SHA256SUMS" in r.stdout


@pytest.mark.parametrize("lang", ["uk", "en", "es"])
def test_language_mismatch(work: Path, lang: str) -> None:
    r = run(work / NAME, "--sha256", OTHER, "--lang", lang)
    assert r.returncode == 1
    assert WORDS[lang]["bad"] in r.stdout
    assert WORDS[lang]["sig"] in r.stdout


@pytest.mark.parametrize("lang", ["uk", "en", "es"])
def test_language_not_found(work: Path, lang: str) -> None:
    sums = put(work, "SHA256SUMS", f"{DIGEST}  another.iso\n")
    r = run(work / NAME, sums, "--lang", lang)
    assert r.returncode == 1
    assert WORDS[lang]["nf"] in r.stdout


@pytest.mark.parametrize("lang", ["uk", "en", "es"])
def test_language_size_mismatch(work: Path, lang: str) -> None:
    m = put(work, "m.json", json.dumps({"file": NAME, "sha256": DIGEST, "size": 1}))
    r = run(work / NAME, m, "--lang", lang, "--json")
    assert r.returncode == 1
    data = out_json(r)
    assert data["language"] == lang
    assert data["status"] == "size_mismatch"
    assert data["signature_checked"] is False
    assert WORDS[lang]["sig"] in data["signature_note"]


def test_signature_is_described_not_checked(work: Path) -> None:
    r = run(work / NAME, "--sha256", DIGEST, "--json")
    data = out_json(r)
    assert data["signature_checked"] is False
    note = data["signature_note"]
    for word in ("minisign", "cosign", "GPG", "does not check signatures"):
        assert word in note


def test_json_ok_fields(work: Path) -> None:
    data = out_json(run(work / NAME, "--sha256", DIGEST, "--json"))
    assert data["status"] == "ok"
    assert data["exit"] == 0
    assert data["actual_sha256"] == DIGEST
    assert data["actual_size"] == len(IMAGE)


def test_json_error_exit_2(work: Path) -> None:
    r = run(work / "missing.iso", "--sha256", DIGEST, "--json")
    assert r.returncode == 2
    data = out_json(r)
    assert data["status"] == "error"
    assert data["error"] == "missing"


def test_unknown_language_exit_2(work: Path) -> None:
    assert run(work / NAME, "--sha256", DIGEST, "--lang", "de").returncode == 2


# --- flag and command line ---------------------------------------------------------------


def test_flag_off_by_default(work: Path) -> None:
    r = run(work / NAME, "--sha256", DIGEST, flag=None, enable=False)
    assert r.returncode == 2
    assert ENABLE_ENV in r.stderr


def test_flag_zero_is_off(work: Path) -> None:
    assert run(work / NAME, "--sha256", DIGEST, flag="0", enable=False).returncode == 2


@pytest.mark.parametrize("flag", ["1", "true", "yes", "on"])
def test_flag_on(work: Path, flag: str) -> None:
    assert run(work / NAME, "--sha256", DIGEST, flag=flag, enable=False).returncode == 0


def test_enable_option(work: Path) -> None:
    assert run(work / NAME, "--sha256", DIGEST, flag=None, enable=True).returncode == 0


def test_enable_env_name() -> None:
    assert vd.ENABLE_ENV == ENABLE_ENV


def test_no_arguments_exit_2() -> None:
    assert run().returncode == 2


def test_image_without_checksum_exit_2(work: Path) -> None:
    assert run(work / NAME).returncode == 2


def test_two_sources_exit_2(work: Path) -> None:
    sums = put(work, "SHA256SUMS", f"{DIGEST}  {NAME}\n")
    assert run(work / NAME, "--sha256", DIGEST, "--sums", sums).returncode == 2
    assert run(work / NAME, sums, "--sha256", DIGEST).returncode == 2


def test_help_exit_0() -> None:
    r = run("--help", flag=None, enable=False)
    assert r.returncode == 0
    assert "--sha256" in r.stdout


def test_main_function(work: Path, capsys: pytest.CaptureFixture) -> None:
    code = vd.main([str(work / NAME), "--sha256", DIGEST, "--enable"], env={})
    assert code == 0
    assert "OK:" in capsys.readouterr().out


# --- hostile inputs ----------------------------------------------------------------------


def test_missing_image_exit_2(work: Path) -> None:
    r = run(work / "nope.iso", "--sha256", DIGEST)
    assert r.returncode == 2
    assert "no such file" in r.stderr


def test_missing_sums_exit_2(work: Path) -> None:
    assert run(work / NAME, work / "nope").returncode == 2


def test_symlink_image_exit_2(work: Path) -> None:
    link = work / "link.iso"
    link.symlink_to(work / NAME)
    r = run(link, "--sha256", DIGEST)
    assert r.returncode == 2
    assert "not a regular file" in r.stderr


def test_symlink_sums_exit_2(work: Path) -> None:
    sums = put(work, "SHA256SUMS", f"{DIGEST}  {NAME}\n")
    link = work / "link-sums"
    link.symlink_to(sums)
    assert run(work / NAME, link).returncode == 2


def test_dangling_symlink_exit_2(work: Path) -> None:
    link = work / "dangling.iso"
    link.symlink_to(work / "nowhere")
    assert run(link, "--sha256", DIGEST).returncode == 2


def test_fifo_image_exit_2(work: Path) -> None:
    fifo = work / "fifo.iso"
    os.mkfifo(fifo)
    r = run(fifo, "--sha256", DIGEST)
    assert r.returncode == 2
    assert "not a regular file" in r.stderr


def test_fifo_sums_exit_2(work: Path) -> None:
    fifo = work / "fifo-sums"
    os.mkfifo(fifo)
    assert run(work / NAME, fifo).returncode == 2


def test_directory_image_exit_2(work: Path) -> None:
    folder = work / "dir.iso"
    folder.mkdir()
    assert run(folder, "--sha256", DIGEST).returncode == 2


def test_directory_sums_exit_2(work: Path) -> None:
    folder = work / "dir-sums"
    folder.mkdir()
    assert run(work / NAME, folder).returncode == 2


def test_device_exit_2(work: Path) -> None:
    if not os.path.exists("/dev/zero"):
        pytest.skip("no /dev/zero")
    assert run("/dev/zero", "--sha256", DIGEST).returncode == 2


def test_hostile_name_in_list_is_escaped(work: Path) -> None:
    sums = put(work, "SHA256SUMS", f"{DIGEST}  evil\u202egnp.osi\n{OTHER}  x.iso\n")
    r = run(work / NAME, sums)
    assert r.returncode == 1
    assert "\u202e" not in r.stdout
    assert "\\u{202e}" in r.stdout


def test_hostile_image_name_is_escaped(work: Path) -> None:
    odd = "a\x1b[31m.iso"
    put(work, odd, IMAGE)
    r = run(work / odd, "--sha256", OTHER)
    assert r.returncode == 1
    assert "\x1b" not in r.stdout
    assert "\\u{001b}" in r.stdout


def test_name_option_traversal_exit_2(work: Path) -> None:
    sums = put(work, "SHA256SUMS", f"{DIGEST}  {NAME}\n")
    assert run(work / NAME, sums, "--name", "../" + NAME).returncode == 2


def test_nothing_is_written(work: Path) -> None:
    sums = put(work, "SHA256SUMS", f"{DIGEST}  {NAME}\n")
    before = sorted(p.name for p in work.iterdir())
    image_before = (work / NAME).read_bytes()
    run(work / NAME, sums)
    assert sorted(p.name for p in work.iterdir()) == before
    assert (work / NAME).read_bytes() == image_before


def test_random_lists_do_not_crash(work: Path) -> None:
    import random

    rng = random.Random(305)
    alphabet = "0123456789abcdef *\\/().=\n\r\t{}[]\"'#-" + NAME
    for i in range(60):
        text = "".join(rng.choice(alphabet) for _ in range(rng.randint(0, 300)))
        sums = put(work, f"r{i}.txt", text.encode("utf-8"))
        r = run(work / NAME, sums)
        assert r.returncode in (0, 1, 2), r.stderr
        assert "Traceback" not in r.stderr
