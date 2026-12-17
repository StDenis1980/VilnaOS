#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Tests for tools/vilna_enroll_bundle.py (D177): bundle, signature, hostile archives, rollback.

Run: python3 tools/test_vilna_enroll_bundle.py   (or pytest). Standard library only, no network, no
root. Every secret here is made up at run time (random) or obviously fake; every name, organisation
and key is invented. Tests that need a good policy file use tools/vilna_policy.py (D174) and are
skipped when it is not in the tools folder; the rest do not need it.
"""

from __future__ import annotations

import ast
import contextlib
import gzip
import io
import json
import os
import random
import secrets
import stat
import subprocess
import sys
import tarfile
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

sys.dont_write_bytecode = True
TOOLS = Path(__file__).resolve().parent
sys.path.insert(0, str(TOOLS))
import vilna_enroll_bundle as eb

HAVE_D174 = eb.vilna_policy is not None
needs_d174 = unittest.skipUnless(
    HAVE_D174, "tools/vilna_policy.py (D174) is not in this folder"
)

SECRET = secrets.token_hex(
    32
).encode()  # a new one every run; it exists only in memory and in temp files
OTHER = secrets.token_hex(32).encode()
FAKE = b"FAKE-test-secret-not-real-0123456789-abcdef"  # obviously fake, not hex
PUBLIC = eb.public_key(SECRET)
OTHER_PUBLIC = eb.public_key(OTHER)


def policy_text(org: str = "example-org") -> bytes:
    return (
        f'version = 1\norg_id = "{org}"\n\n[policy.screen-lock]\nkind = "screen_lock"\nvalue = 5\n'
        'enforce = true\nreason = "Office rule"\n\n[policy.usb]\nkind = "removable_media"\n'
        'value = "read_only"\nenforce = false\n'
    ).encode()


def profile_text(
    org: str = "example-org", name: str = "front desk", role: str = "workstation"
) -> bytes:
    return f'version = 1\norg_id = "{org}"\nname = "{name}"\nrole = "{role}"\n'.encode()


KEY = PUBLIC + b"\n"  # org.key is the public key of SECRET


def build(
    version: int = 3, org: str = "example-org", secret: bytes = SECRET
) -> eb.Built:
    return eb.build_bundle(
        profile_text(org),
        policy_text(org),
        eb.public_key(secret) + b"\n",
        version,
        secret,
    )


# --- a tar archive written by hand, so that it can be wrong in ways tarfile will not write --------


def raw_header(
    name: str,
    typeflag: bytes = b"0",
    size: int = 0,
    linkname: str = "",
    mode: int = 0o600,
) -> bytes:
    h = bytearray(512)

    def put(offset: int, value: bytes, length: int) -> None:
        h[offset : offset + length] = value[:length].ljust(length, b"\0")

    put(0, name.encode(), 100)
    put(100, b"%07o\0" % mode, 8)
    put(108, b"0000000\0", 8)
    put(116, b"0000000\0", 8)
    put(124, b"%011o\0" % size, 12)
    put(136, b"00000000000\0", 12)
    h[148:156] = b"        "
    h[156:157] = typeflag
    put(157, linkname.encode(), 100)
    put(257, b"ustar\0", 6)
    put(263, b"00", 2)
    h[148:156] = b"%06o\0 " % sum(h)
    return bytes(h)


def raw_tar(members: list[tuple[bytes, bytes]]) -> bytes:
    """members: (header, data). The data is padded to a block."""
    out = b""
    for header, data in members:
        out += header + data + b"\0" * (-len(data) % 512)
    return out + b"\0" * 1024


def member(
    name: str, data: bytes = b"x", typeflag: bytes = b"0", linkname: str = ""
) -> tuple[bytes, bytes]:
    return raw_header(
        name, typeflag, len(data) if typeflag == b"0" else 0, linkname
    ), data if typeflag == b"0" else b""


def signed(tar: bytes, secret: bytes = SECRET) -> tuple[bytes, str]:
    return tar, eb.sign(tar, secret)


def verify(tar: bytes, sig: str, secret: bytes = SECRET, **kw) -> eb.Verified:
    """Verify with the public key of `secret`, the way a workstation that trusts it would."""
    return eb.verify_bundle(tar, sig, eb.public_key(secret), **kw)


def codes(result) -> list[str]:
    return [p.code for p in result.problems if not p.warning]


def run(argv: list[str], env: dict[str, str] | None = None) -> tuple[int, str, str]:
    """Run main() with its own environment (never the real one). Returns code, stdout, stderr."""
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        code = eb.main(argv, env if env is not None else {})
    return code, out.getvalue(), err.getvalue()


ON = {eb.ENV_FLAG: "1"}


class Tmp(unittest.TestCase):
    def setUp(self) -> None:
        holder = tempfile.TemporaryDirectory()
        self.addCleanup(holder.cleanup)
        self.dir = Path(holder.name)

    def write(self, name: str, data: bytes, mode: int = 0o600) -> str:
        path = self.dir / name
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, mode)
        with os.fdopen(fd, "wb") as handle:
            handle.write(data)
        os.chmod(path, mode)
        return str(path)

    def inputs(self, org: str = "example-org") -> dict[str, str]:
        return {
            "profile": self.write("profile.toml", profile_text(org)),
            "policy": self.write("policy.toml", policy_text(org)),
            "key": self.write("org.key", KEY),
            "secret": self.write("secret", SECRET + b"\n"),
            "public": self.write("public", PUBLIC + b"\n", 0o644),
        }

    def cli_build(self, version: int = 3, org: str = "example-org") -> dict[str, str]:
        files = self.inputs(org)
        out = str(self.dir / "enroll.tar")
        code, _, err = run(
            [
                "build",
                "--profile",
                files["profile"],
                "--policy",
                files["policy"],
                "--org-key",
                files["key"],
                "--bundle-version",
                str(version),
                "--out",
                out,
                "--secret-file",
                files["secret"],
            ],
            ON,
        )
        self.assertEqual(code, 0, err)
        files["tar"] = out
        return files


# --- the switch -----------------------------------------------------------------------------------


class Switch(Tmp):
    def test_it_is_off_by_default(self):
        self.assertFalse(eb.enabled({}))
        for value in ("", "0", "no", "off", "false", "2", "enabled", " "):
            self.assertFalse(eb.enabled({eb.ENV_FLAG: value}), value)
        for value in ("1", "true", "TRUE", "yes", "On", " 1 "):
            self.assertTrue(eb.enabled({eb.ENV_FLAG: value}), value)

    def test_every_command_refuses_with_exit_2_while_it_is_off_and_does_nothing(self):
        files = self.inputs()
        out = str(self.dir / "enroll.tar")
        calls = [
            ["genkey", "--out", str(self.dir / "newsecret")],
            [
                "build",
                "--profile",
                files["profile"],
                "--policy",
                files["policy"],
                "--org-key",
                files["key"],
                "--bundle-version",
                "1",
                "--out",
                out,
                "--secret-file",
                files["secret"],
            ],
            ["verify", out, "--public-key-file", files["public"]],
        ]
        for argv in calls:
            for env in ({}, {eb.ENV_FLAG: "0"}):
                code, stdout, stderr = run(argv, env)
                self.assertEqual(code, 2, argv)
                self.assertEqual(stdout, "")
                self.assertIn("switched off", stderr)
        self.assertFalse((self.dir / "newsecret").exists())
        self.assertFalse(Path(out).exists())

    def test_help_works_while_it_is_off(self):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            self.assertEqual(eb.main(["--help"], {}), 0)
        self.assertIn("VILNA_ENROLL_BUNDLE", out.getvalue())

    def test_a_wrong_call_is_exit_2(self):
        for argv in ([], ["frobnicate"], ["verify"], ["build", "--out", "x"]):
            with contextlib.redirect_stderr(io.StringIO()):
                self.assertEqual(eb.main(argv, ON), 2, argv)

    def test_the_real_script_is_off_without_the_variable_and_works_with_it(self):
        script = str(TOOLS / "vilna_enroll_bundle.py")
        base = {k: v for k, v in os.environ.items() if k != eb.ENV_FLAG}
        off = subprocess.run(
            [sys.executable, script, "genkey", "--out", str(self.dir / "s")],
            env=base,
            check=False,
            capture_output=True,
            text=True,
            timeout=60,
        )
        self.assertEqual(off.returncode, 2)
        self.assertFalse((self.dir / "s").exists())
        on = subprocess.run(
            [sys.executable, script, "genkey", "--out", str(self.dir / "s")],
            env={**base, eb.ENV_FLAG: "1"},
            check=False,
            capture_output=True,
            text=True,
            timeout=60,
        )
        self.assertEqual(on.returncode, 0, on.stderr)
        self.assertEqual(stat.S_IMODE((self.dir / "s").stat().st_mode), 0o600)


# --- the secret -----------------------------------------------------------------------------------


class Secret(Tmp):
    def test_only_a_64_character_hex_key_is_a_private_key(self):
        for bad in (
            b"",
            b"short",
            b"a" * 63,
            b"a1" * 33,
            b"x" * 5000,
            b"A1" * 32,  # upper case
            b"g1" * 32,  # not hex
            b" " + b"a1" * 31 + b"b",
            b"caf\xc3\xa9" * 12,
            b"0" * 64,  # too regular
            b"ab" * 32,
        ):
            self.assertIsNotNone(eb.secret_problem(bad), bad[:20])
        self.assertIsNone(eb.secret_problem(SECRET))
        self.assertIsNotNone(eb.secret_problem(FAKE))

    def test_a_public_key_is_64_hex_characters_too(self):
        self.assertIsNone(eb.public_problem(PUBLIC))
        for bad in (b"", PUBLIC[:-1], PUBLIC + b"0", PUBLIC.upper(), b"g" * 64):
            self.assertIsNotNone(eb.public_problem(bad), bad[:20])
        self.assertEqual(eb.public_key(SECRET), PUBLIC)
        self.assertNotEqual(PUBLIC, OTHER_PUBLIC)

    def test_a_secret_file_of_another_owner_is_refused(self):
        path = self.write("s", SECRET)
        with (
            mock.patch.object(eb.os, "geteuid", return_value=os.geteuid() + 1),
            self.assertRaises(eb.InputError) as ctx,
        ):
            eb.read_secret_file(path)
        self.assertIn("not owned by you", str(ctx.exception))
        self.assertEqual(eb.read_secret_file(path), SECRET)

    def test_the_answer_never_contains_the_secret(self):
        for bad in (b"0" * 64, b"ab" * 32, b"A1" * 32):
            self.assertNotIn(bad.decode(), eb.secret_problem(bad))

    def test_a_secret_file_is_read_and_its_newline_dropped(self):
        path = self.write("s", SECRET + b"\r\n")
        self.assertEqual(eb.read_secret_file(path), SECRET)

    def test_a_secret_file_others_can_read_is_refused(self):
        for mode in (0o644, 0o640, 0o604, 0o666, 0o660):
            path = self.write(f"s{mode:o}", SECRET, mode)
            with self.assertRaises(eb.InputError) as ctx:
                eb.read_secret_file(path)
            self.assertIn("chmod 600", str(ctx.exception))
            self.assertNotIn(SECRET.decode(), str(ctx.exception))

    def test_a_link_a_folder_a_missing_file_and_a_big_file_are_refused(self):
        good = self.write("good", SECRET)
        (self.dir / "link").symlink_to(good)
        os.mkfifo(self.dir / "fifo", 0o600)
        big = self.write("big", b"a1b2" * 2000)
        for path in (
            str(self.dir / "link"),
            str(self.dir),
            str(self.dir / "nothing"),
            str(self.dir / "fifo"),
            big,
        ):
            with self.assertRaises(eb.InputError, msg=path):
                eb.read_secret_file(path)

    def test_the_secret_may_come_from_the_environment_and_a_file_wins(self):
        files = self.inputs()
        env = {**ON, eb.ENV_SECRET: SECRET.decode()}
        out = str(self.dir / "enroll.tar")
        args = [
            "build",
            "--profile",
            files["profile"],
            "--policy",
            files["policy"],
            "--org-key",
            files["key"],
            "--bundle-version",
            "1",
            "--out",
            out,
        ]
        if HAVE_D174:
            self.assertEqual(run(args, env)[0], 0)
            envp = {**ON, eb.ENV_PUBLIC: PUBLIC.decode()}
            self.assertEqual(run(["verify", out], envp)[0], 0)
            # the file is used before the environment: a wrong key file means a refusal
            wrong = self.write("wrong", OTHER_PUBLIC + b"\n")
            self.assertEqual(
                run(["verify", out, "--public-key-file", wrong], envp)[0], 1
            )

    def test_no_secret_at_all_is_exit_2(self):
        files = self.inputs()
        code, _, err = run(
            ["verify", files["profile"], "--public-key-file", str(self.dir / "none")],
            ON,
        )
        self.assertEqual(code, 2)
        code, _, err = run(["verify", files["profile"]], ON)
        self.assertEqual((code, "VILNA_ENROLL_SECRET" in err), (2, False))
        self.assertIn("VILNA_ENROLL_PUBLIC_KEY", err)
        code, _, err = run(["build", "--profile", "p", "--policy", "q", "--bundle-version", "1", "--out", "o"], ON)
        self.assertEqual((code, "VILNA_ENROLL_SECRET" in err), (2, True))

    def test_a_weak_environment_secret_is_exit_2(self):
        for argv, name in (
            (["verify", "x"], eb.ENV_PUBLIC),
            (["build", "--profile", "p", "--policy", "q", "--bundle-version", "1", "--out", "o"], eb.ENV_SECRET),
        ):
            code, _, err = run(argv, {**ON, name: "tooshort"})
            self.assertEqual(code, 2)
            self.assertNotIn("tooshort", err)

    def test_there_is_no_way_to_give_the_secret_on_the_command_line(self):
        for argv in (
            ["verify", "x", "--secret", SECRET.decode()],
            ["verify", "x", "--secret=" + SECRET.decode()],
            ["build", "--secre=" + SECRET.decode()],
            ["verify", "x", "--secret-file"],
            ["build", "--sec", SECRET.decode()],
            ["--secret", SECRET.decode(), "verify", "x"],
        ):
            with contextlib.redirect_stderr(io.StringIO()) as err:
                self.assertEqual(eb.main(argv, ON), 2, argv)
            self.assertNotIn(SECRET.decode(), err.getvalue())
            if "--secret-file" not in argv:
                self.assertIn("never given as an argument", err.getvalue())

    def test_genkey_writes_the_public_key_next_to_it_and_it_works_end_to_end(self):
        path = str(self.dir / "org")
        code, out, err = run(["genkey", "--out", path], ON)
        self.assertEqual(code, 0, err)
        private = Path(path).read_text().strip().encode()
        public = Path(path + ".pub").read_text()
        self.assertEqual(public, eb.public_key(private).decode() + "\n")
        self.assertNotIn(private.decode(), out + err)
        self.assertIn(path + ".pub", out)
        if HAVE_D174:
            files = self.inputs()
            tar = str(self.dir / "e.tar")
            built = run(
                [
                    "build",
                    "--profile",
                    files["profile"],
                    "--policy",
                    files["policy"],
                    "--bundle-version",
                    "2",
                    "--out",
                    tar,
                    "--secret-file",
                    path,
                ],
                ON,
            )
            self.assertEqual(built[0], 0, built[2])
            ok = run(["verify", tar, "--public-key-file", path + ".pub"], ON)
            self.assertEqual(ok[0], 0, ok[2])
            # the private key given as a public key, and another organisation's key, do not verify
            self.assertEqual(run(["verify", tar, "--public-key-file", path], ON)[0], 1)
            other = run(["verify", tar, "--public-key-file", files["public"]], ON)
            self.assertEqual(other[0], 1)

    def test_gensalt_and_build_with_the_salt(self):
        salt_path = str(self.dir / "salt")
        code, out, err = run(["gensalt", "--out", salt_path], ON)
        self.assertEqual(code, 0, err)
        text = Path(salt_path).read_text()
        self.assertRegex(text, r"^[0-9a-f]{64}\n$")
        self.assertNotIn(text.strip(), out + err)
        self.assertEqual(stat.S_IMODE(os.stat(salt_path).st_mode), 0o600)
        self.assertEqual(run(["gensalt", "--out", salt_path], ON)[0], 2)  # never overwrites
        if HAVE_D174:
            files = self.inputs()
            tar = str(self.dir / "s.tar")
            args = [
                "build",
                "--profile",
                files["profile"],
                "--policy",
                files["policy"],
                "--bundle-version",
                "1",
                "--out",
                tar,
                "--secret-file",
                files["secret"],
                "--org-salt-file",
                salt_path,
            ]
            self.assertEqual(run(args, ON)[0], 0)
            result = eb.verify_bundle(
                Path(tar).read_bytes(), Path(tar + ".sig").read_bytes(), PUBLIC
            )
            self.assertEqual(result.bundle.org_salt, text.strip())

    def test_genkey_leaves_nothing_behind_when_the_public_file_cannot_be_made(self):
        path = self.dir / "org"
        (self.dir / "org.pub").write_text("in the way")
        self.assertEqual(run(["genkey", "--out", str(path)], ON)[0], 2)
        self.assertFalse(path.exists())

    def test_without_the_ed25519_module_every_command_refuses(self):
        with mock.patch.object(eb, "vilna_ed25519", None):
            self.assertEqual(
                codes(eb.verify_bundle(b"", "", PUBLIC)), ["dependency"]
            )
            self.assertEqual(
                [p.code for p in eb.build_bundle(b"", b"", KEY, 1, SECRET).problems],
                ["dependency"],
            )
            self.assertEqual(run(["genkey", "--out", str(self.dir / "x")], ON)[0], 2)

    def test_genkey_writes_a_random_private_file_and_never_overwrites(self):
        path = str(self.dir / "new")
        code, out, err = run(["genkey", "--out", path], ON)
        self.assertEqual(code, 0, err)
        text = Path(path).read_text()
        self.assertRegex(text, r"^[0-9a-f]{64}\n$")
        self.assertNotIn(text.strip(), out + err)
        self.assertEqual(stat.S_IMODE(os.stat(path).st_mode), 0o600)
        self.assertIsNone(eb.secret_problem(text.strip().encode()))
        again = run(["genkey", "--out", path], ON)
        self.assertEqual(again[0], 2)
        self.assertEqual(Path(path).read_text(), text)
        run(["genkey", "--out", str(self.dir / "other")], ON)
        self.assertNotEqual(Path(self.dir / "other").read_text(), text)
        (self.dir / "ln").symlink_to(self.dir / "target-not-there")
        self.assertEqual(run(["genkey", "--out", str(self.dir / "ln")], ON)[0], 2)
        self.assertFalse((self.dir / "target-not-there").exists())


# --- building -------------------------------------------------------------------------------------


@needs_d174
class Build(Tmp):
    def test_a_good_bundle_verifies_and_holds_four_files(self):
        built = build()
        self.assertTrue(built.ok, built.problems)
        result = verify(built.tar, built.sig)
        self.assertTrue(result.ok, result.problems)
        self.assertEqual(
            (result.bundle.org_id, result.bundle.version), ("example-org", 3)
        )
        self.assertEqual(sorted(result.bundle.files), sorted(eb.ALLOWED_NAMES))
        with tarfile.open(fileobj=io.BytesIO(built.tar)) as tar:
            self.assertEqual([m.name for m in tar], list(eb.ALLOWED_NAMES))
            for m in tar:
                self.assertTrue(m.isreg())
                self.assertEqual(
                    (m.mtime, m.uid, m.gid, m.uname, m.gname, m.mode),
                    (0, 0, 0, "", "", 0o600),
                )

    def test_the_same_inputs_give_the_same_bytes(self):
        a, b = build(), build()
        self.assertEqual((a.tar, a.sig), (b.tar, b.sig))
        self.assertNotEqual(build(4).tar, a.tar)
        self.assertNotEqual(build(3, secret=OTHER).sig, a.sig)

    def test_the_policy_in_the_bundle_is_the_canonical_text_of_d174(self):
        built = build()
        stored = verify(built.tar, built.sig).bundle.files["policy.toml"]
        parsed = eb.vilna_policy.parse_policy(policy_text())
        self.assertEqual(stored, eb.vilna_policy.dump_policy(parsed.policy).encode())
        self.assertTrue(eb.vilna_policy.parse_policy(stored).policy == parsed.policy)

    def test_organisations_in_any_alphabet_round_trip(self):
        for org in ("example-org", "Ромашка", "tienda ñandú", "org.1_x-y", "会社"):
            built = build(7, org)
            self.assertTrue(built.ok, (org, built.problems))
            self.assertEqual(verify(built.tar, built.sig).bundle.org_id, org)

    def test_a_bad_policy_is_refused_with_the_d174_message(self):
        bad = policy_text().replace(b"value = 5", b"value = 500")
        built = eb.build_bundle(profile_text(), bad, KEY, 1, SECRET)
        self.assertFalse(built.ok)
        self.assertEqual(codes(built), ["policy"])
        self.assertIn("policy.toml, line", built.problems[0].message)
        for text in (
            b"",
            b"\xff\xfe",
            b"version = 1",
            policy_text() + b"\nextra = 1\n",
            b"[" * 50000,
        ):
            self.assertFalse(eb.build_bundle(profile_text(), text, KEY, 1, SECRET).ok)

    def test_profile_faults(self):
        cases = {
            "unknown key": profile_text() + b"extra = 1\n",
            "bad role": profile_text(role="admin"),
            "empty name": profile_text(name=""),
            "invisible in the name": profile_text(name="a\u202eb"),
            "long name": profile_text(name="x" * 65),
            "name with a newline": profile_text(name="a\\nb"),
            "other organisation": profile_text(org="other-org"),
            "version as text": profile_text().replace(b"version = 1", b'version = "1"'),
            "version true": profile_text().replace(b"version = 1", b"version = true"),
            "version 2": profile_text().replace(b"version = 1", b"version = 2"),
            "not utf-8": b"\xff\xfe\x00",
            "nested too deep": b"a = " + b"[" * 60000,
            "too large": profile_text() + b"# " + b"x" * 70000,
            "not toml": b"this is not toml",
            "a list for the role": profile_text().replace(
                b'"workstation"', b'["workstation"]'
            ),
        }
        for label, data in cases.items():
            built = eb.build_bundle(data, policy_text(), KEY, 1, SECRET)
            self.assertFalse(built.ok, label)
            self.assertTrue(
                all(p.code in ("content", "limit") for p in built.problems),
                (label, built.problems),
            )

    def test_org_key_faults(self):
        cases = [
            b"",
            b"   \n",
            b"\xff\xfe",
            b"has a nul\x00",
            b"a\x1b[31mred",
            ("x" * 8193).encode(),
            b"FAKE ORG PUBLIC KEY",
            PUBLIC[:-1] + b"\n",
            PUBLIC + b"0\n",
            PUBLIC.upper() + b"\n",
            PUBLIC + b"\n\n",
            OTHER_PUBLIC + b"\n",  # a public key, but not the one of this private key
        ]
        for data in cases:
            self.assertFalse(
                eb.build_bundle(profile_text(), policy_text(), data, 1, SECRET).ok,
                data[:20],
            )
        for good in (PUBLIC, PUBLIC + b"\n"):
            self.assertTrue(
                eb.build_bundle(profile_text(), policy_text(), good, 1, SECRET).ok
            )

    def test_the_org_key_in_a_bundle_is_the_public_key_of_the_signer(self):
        built = build()
        self.assertEqual(built.bundle.files["org.key"], PUBLIC + b"\n")
        other = eb.verify_bundle(built.tar, built.sig, OTHER_PUBLIC)
        self.assertEqual(codes(other), ["signature"])

    def test_the_organisation_salt_is_optional_and_comes_back_from_verify(self):
        salt = secrets.token_hex(32).encode()
        without = build()
        self.assertIsNone(verify(without.tar, without.sig).bundle.org_salt)
        built = eb.build_bundle(
            profile_text(), policy_text(), KEY, 3, SECRET, org_salt=salt
        )
        self.assertTrue(built.ok, built.problems)
        self.assertEqual(verify(built.tar, built.sig).bundle.org_salt, salt.decode())
        self.assertIn(b"org_salt", verify(built.tar, built.sig).bundle.files["manifest.toml"])
        self.assertNotEqual(built.tar, without.tar)

    def test_a_bad_salt_is_refused_when_building_and_in_a_signed_manifest(self):
        for bad in (b"", b"abc", b"a1" * 33, b"A1" * 32, b"0" * 64, b"g1" * 32, "é".encode()):
            built = eb.build_bundle(
                profile_text(), policy_text(), KEY, 1, SECRET, org_salt=bad
            )
            self.assertFalse(built.ok, bad)
            self.assertIsNotNone(eb.salt_problem(bad))
        self.assertIsNone(eb.salt_problem(secrets.token_hex(32).encode()))

    def test_versions(self):
        for bad in (0, -1, 2**31, 2**40, True, False, "3", 3.0, None):
            self.assertFalse(
                eb.build_bundle(profile_text(), policy_text(), KEY, bad, SECRET).ok,
                repr(bad),
            )
        for good in (1, 2**31 - 1):
            self.assertTrue(
                eb.build_bundle(profile_text(), policy_text(), KEY, good, SECRET).ok
            )

    def test_a_weak_secret_builds_nothing(self):
        built = eb.build_bundle(profile_text(), policy_text(), KEY, 1, b"short")
        self.assertEqual((built.tar, built.sig, codes(built)), (None, None, ["secret"]))

    def test_the_policy_is_stored_in_the_canonical_form_whatever_its_layout(self):
        messy = (
            b"# a comment\norg_id = 'example-org'\nversion = 1\n\n\n[policy.usb]\nenforce=false\n"
            b"value='read_only'  # why not\nkind='removable_media'\n\n[policy.screen-lock]\n"
            b'reason = "Office rule"\nenforce = true\nvalue = 5\nkind = "screen_lock"\n'
        )
        built = eb.build_bundle(profile_text(), messy, KEY, 1, SECRET)
        self.assertTrue(built.ok, built.problems)
        stored = verify(built.tar, built.sig).bundle.files["policy.toml"]
        self.assertNotEqual(stored, messy)
        self.assertEqual(
            stored,
            eb.vilna_policy.dump_policy(
                eb.vilna_policy.parse_policy(messy).policy
            ).encode(),
        )
        self.assertEqual(
            stored,
            build().tar
            and verify(build().tar, build().sig).bundle.files["policy.toml"],
        )

    def test_a_bundle_that_does_not_pass_its_own_check_is_not_returned(self):
        failed = eb.Verified(None, (eb.Problem("content", "made up"),))
        with mock.patch.object(eb, "verify_bundle", return_value=failed):
            built = eb.build_bundle(profile_text(), policy_text(), KEY, 1, SECRET)
        self.assertEqual((built.tar, built.sig, built.ok), (None, None, False))

    def test_what_is_built_is_small(self):
        self.assertLess(len(build().tar), 20_000)


# --- the signature --------------------------------------------------------------------------------


@needs_d174
class Signature(unittest.TestCase):
    def setUp(self):
        self.built = build()

    def test_a_forged_signature_is_refused(self):
        forged = f"{eb.SIG_MAGIC} {eb.SIG_SCHEME} {eb.SIG_ALG} " + secrets.token_hex(64) + "\n"
        result = verify(self.built.tar, forged)
        self.assertEqual((result.ok, codes(result)), (False, ["signature"]))
        self.assertIsNone(result.bundle)

    def test_the_wrong_secret_and_a_flipped_byte_are_refused(self):
        self.assertEqual(
            codes(verify(self.built.tar, self.built.sig, OTHER)), ["signature"]
        )
        for i in (0, 10, 600, 1100, 1600, 5000, len(self.built.tar) - 1):
            tar = bytearray(self.built.tar)
            tar[i] ^= 1
            self.assertEqual(
                codes(verify(bytes(tar), self.built.sig)), ["signature"], i
            )
        self.assertEqual(
            codes(verify(self.built.tar + b"\0", self.built.sig)), ["signature"]
        )
        self.assertEqual(
            codes(verify(self.built.tar[:-1], self.built.sig)), ["signature"]
        )

    def test_the_signature_of_another_bundle_is_refused(self):
        self.assertEqual(codes(verify(self.built.tar, build(4).sig)), ["signature"])

    def test_a_signature_in_the_wrong_form_is_refused(self):
        good = self.built.sig
        mac = good.split()[-1]
        bad = [
            "",
            "\n",
            mac,
            good.upper(),
            good.replace(" 2 ed25519", " 1 hmac-sha256"),
            good.replace(" 2 ", " 3 "),
            good + "x",
            good + "\n",
            good.rstrip("\n") + " ",
            " " + good,
            good.replace(mac, mac[:-1]),
            good.replace(mac, mac + "0"),
            good.replace(mac, mac.upper()),
            good.replace(mac[0], "g", 1),
            good.replace(" ", "  "),
            good.replace("\n", "\r\n"),
            good + good,
            "x" * 600,
            good.replace("vilna", "vilnb"),
            "\u00e9" + good,
        ]
        for sig in bad:
            self.assertEqual(
                codes(verify(self.built.tar, sig)), ["signature"], repr(sig[:60])
            )
        self.assertEqual(
            codes(verify(self.built.tar, b"\xff\xfe" + good.encode())), ["signature"]
        )
        self.assertTrue(
            verify(self.built.tar, good.rstrip("\n")).ok
        )  # the final newline is optional

    def test_the_old_shared_secret_scheme_is_refused(self):
        import hashlib
        import hmac

        plain = hmac.new(SECRET, self.built.tar, hashlib.sha256).hexdigest()
        self.assertEqual(
            codes(verify(self.built.tar, f"{eb.SIG_MAGIC} 1 hmac-sha256 {plain}\n")),
            ["signature"],
        )

    def test_a_signature_over_the_bytes_without_the_domain_is_refused(self):
        import vilna_ed25519

        raw = vilna_ed25519.sign(bytes.fromhex(SECRET.decode()), self.built.tar)
        sig = f"{eb.SIG_MAGIC} {eb.SIG_SCHEME} {eb.SIG_ALG} {raw.hex()}\n"
        self.assertEqual(codes(verify(self.built.tar, sig)), ["signature"])

    def test_the_computer_holds_only_the_public_key(self):
        # a computer that trusts the public key cannot sign: the public key is not a private key
        self.assertNotEqual(PUBLIC, SECRET)
        self.assertEqual(len(PUBLIC), 64)
        self.assertNotEqual(codes(eb.verify_bundle(self.built.tar, self.built.sig, SECRET)), [])

    def test_nothing_inside_the_archive_is_read_before_the_signature_is_checked(self):
        hostile = raw_tar(
            [member("../evil", b"x" * 100), member("a", typeflag=b"2", linkname="a")]
        )
        boom = AssertionError("content was read before the signature was checked")
        later = build(4).sig
        with (
            mock.patch.object(eb.tarfile, "open", side_effect=boom),
            mock.patch.object(eb.tomllib, "loads", side_effect=boom),
            mock.patch.object(eb.vilna_policy, "parse_policy", side_effect=boom),
        ):
            for tar, sig in (
                (hostile, eb.sign(hostile, OTHER)),
                (hostile, "junk"),
                (self.built.tar, later),
                (b"", ""),
            ):
                self.assertEqual(codes(verify(tar, sig)), ["signature"])

    def test_the_signature_is_checked_once_by_ed25519(self):
        with mock.patch.object(
            eb.vilna_ed25519, "verify", wraps=eb.vilna_ed25519.verify
        ) as spy:
            verify(self.built.tar, self.built.sig)
        self.assertEqual(spy.call_count, 1)

    def test_no_message_holds_the_secret(self):
        results = [
            verify(self.built.tar, self.built.sig, OTHER),
            verify(self.built.tar, "x"),
            eb.verify_bundle(self.built.tar, self.built.sig, b"short"),
        ]
        for result in results:
            for problem in result.problems:
                self.assertNotIn(SECRET.decode(), problem.message)
                self.assertNotIn(OTHER.decode(), problem.message)


# --- hostile archives, correctly signed -----------------------------------------------------------


class Archive(unittest.TestCase):
    """The attacker has the secret (this is the weakness of a shared secret) or the secret leaked:
    the archive is signed, and the archive layer must still refuse it."""

    def refused(self, members, *codes_wanted):
        tar = raw_tar(members) if isinstance(members, list) else members
        result = verify(*signed(tar))
        self.assertFalse(result.ok)
        self.assertIsNone(result.bundle)
        self.assertIn(codes(result)[0], codes_wanted, result.problems)
        return result

    def test_zip_slip_names(self):
        names = [
            "../evil",
            "../../etc/cron.d/x",
            "/etc/passwd",
            "/abs",
            "a/../../b",
            "policy.toml/../../x",
            "sub/policy.toml",
            "./policy.toml",
            "..",
            ".",
            "\\evil",
            "..\\..\\evil",
            "C:\\evil",
            "policy.toml/",
            "a/b/c/d",
            "manifest.toml/..",
            "%2e%2e/x",
            "policy.toml ",
            "POLICY.TOML",
            "policy.toml\u200b",
            "policy.toml\n",
        ]
        for name in names:
            self.refused([member(name)], "path", "type", "archive")

    def test_the_names_are_the_four_and_nothing_else(self):
        for name in ("evil.toml", "profile.toml.bak", ".hidden", "org.key2", "x"):
            self.refused([member(name)], "path")

    def test_zip_slip_through_pax_and_gnu_headers(self):
        for fmt in (tarfile.PAX_FORMAT, tarfile.GNU_FORMAT):
            buf = io.BytesIO()
            with tarfile.open(fileobj=buf, mode="w", format=fmt) as tar:
                info = tarfile.TarInfo("manifest.toml")
                info.size = 1
                info.pax_headers = {"path": "../" * 3 + "evil"}
                tar.addfile(info, io.BytesIO(b"x"))
                long = tarfile.TarInfo("d/" * 80 + "x")
                tar.addfile(long, io.BytesIO(b""))
            self.refused(buf.getvalue(), "path", "archive")

    def test_symbolic_links_and_looping_links(self):
        self.refused(
            [member("policy.toml", typeflag=b"2", linkname="policy.toml")], "type"
        )
        self.refused(
            [
                member("manifest.toml", typeflag=b"2", linkname="profile.toml"),
                member("profile.toml", typeflag=b"2", linkname="manifest.toml"),
            ],
            "type",
        )
        self.refused(
            [member("policy.toml", typeflag=b"2", linkname="/etc/passwd")], "type"
        )
        self.refused([member("policy.toml", typeflag=b"2", linkname="../../x")], "type")
        self.refused([member("loop", typeflag=b"2", linkname="loop/loop")], "type")
        # a ring of 200 links is refused at the first one, it is never followed
        ring = [
            member(f"l{i}", typeflag=b"2", linkname=f"l{(i + 1) % 200}")
            for i in range(200)
        ]
        started = time.monotonic()
        self.refused(ring, "type")
        self.assertLess(time.monotonic() - started, 2)

    def test_the_reader_never_follows_a_link_it_has_on_disk(self):
        with tempfile.TemporaryDirectory() as tmp:
            (Path(tmp) / "a").symlink_to(Path(tmp) / "b")
            (Path(tmp) / "b").symlink_to(Path(tmp) / "a")
            with self.assertRaises(eb.InputError):
                eb.read_file(str(Path(tmp) / "a"), 100)
            with self.assertRaises(eb.InputError):
                eb.read_secret_file(str(Path(tmp) / "b"))

    def test_hard_links(self):
        self.refused(
            [
                member("manifest.toml"),
                member("policy.toml", typeflag=b"1", linkname="manifest.toml"),
            ],
            "type",
        )
        self.refused(
            [member("policy.toml", typeflag=b"1", linkname="/etc/shadow")], "type"
        )

    def test_folders_devices_pipes_sparse_files_and_the_unknown(self):
        for flag in (
            b"5",
            b"3",
            b"4",
            b"6",
            b"7",
            b"S",
            b"x",
            b"g",
            b"L",
            b"K",
            b"V",
            b"D",
            b"Z",
            b"M",
            b"N",
        ):
            self.refused(
                [member("policy.toml", typeflag=flag)], "type", "archive", "path"
            )

    def test_a_sparse_file_made_with_a_pax_header_is_refused(self):
        # tarfile reads this as a plain regular file with the name policy.toml and a made-up size
        buf = io.BytesIO()
        with tarfile.open(fileobj=buf, mode="w", format=tarfile.PAX_FORMAT) as tar:
            info = tarfile.TarInfo("GNUSparseFile.0/x")
            info.size = 512
            info.pax_headers = {
                "GNU.sparse.map": "0,1",
                "GNU.sparse.size": "1000",
                "GNU.sparse.name": "policy.toml",
                "GNU.sparse.major": "0",
                "GNU.sparse.minor": "1",
            }
            tar.addfile(info, io.BytesIO(b"x" * 512))
        with tarfile.open(fileobj=io.BytesIO(buf.getvalue())) as tar:
            seen = next(iter(tar))
            self.assertEqual(
                (seen.name, seen.isreg()), ("policy.toml", True)
            )  # it looks plain
        self.refused(buf.getvalue(), "type")

    def test_a_file_twice_and_a_file_missing_and_too_many(self):
        four = [member(n) for n in eb.ALLOWED_NAMES]
        self.refused(four[:3], "archive")
        self.refused([four[0], four[0], four[1], four[2]], "archive")
        self.refused(four + [member("manifest.toml")], "limit")
        self.refused([member("policy.toml")] * 40, "limit", "archive")
        self.refused([member("policy.toml")] * 5000, "size")
        self.refused(b"\0" * 1024, "archive")  # an empty archive

    def test_a_member_that_claims_a_great_size(self):
        self.refused([(raw_header("policy.toml", size=8**11 - 1), b"")], "limit")
        self.refused(
            [
                (
                    raw_header("policy.toml", size=eb.FILE_LIMITS["policy.toml"] + 1),
                    b"x" * 4096,
                )
            ],
            "limit",
        )
        self.refused(
            [(raw_header("org.key", size=eb.FILE_LIMITS["org.key"] + 1), b"x" * 9000)],
            "limit",
        )
        self.refused(
            [(raw_header("profile.toml", size=100), b"short")], "archive"
        )  # less data than it claims

    def test_what_is_not_a_plain_tar_archive(self):
        for blob in (
            b"",
            b"x",
            b"\0" * 511,
            b"\xff" * 1024,
            os.urandom(4096),
            b"PK\x03\x04" + b"\0" * 600,
            raw_tar([member("manifest.toml")])[:700],
            b"ustar" * 200,
        ):
            self.refused(blob, "archive")

    def test_a_compressed_archive_and_a_decompression_bomb_are_refused(self):
        inner = raw_tar([member(n) for n in eb.ALLOWED_NAMES])
        self.refused(gzip.compress(inner), "archive")
        bomb = gzip.compress(
            b"\0" * (64 * 1024 * 1024), 9
        )  # about 64 KiB that would grow to 64 MiB
        self.assertLess(len(bomb), 200_000)
        started = time.monotonic()
        self.refused(bomb, "archive")
        self.assertLess(time.monotonic() - started, 2)
        import bz2
        import lzma

        for packed in (bz2.compress(inner), lzma.compress(inner)):
            self.refused(packed, "archive")


class Huge(Tmp):
    def test_an_archive_over_the_limit_is_refused_before_anything_is_computed(self):
        big = b"\0" * (eb.MAX_BUNDLE + 1)
        with mock.patch.object(
            eb.vilna_ed25519,
            "verify",
            side_effect=AssertionError("computed on a huge archive"),
        ):
            result = verify(big, "x")
        self.assertEqual(codes(result), ["size"])
        self.assertEqual(
            codes(verify(b"\0" * eb.MAX_BUNDLE, "x")), ["signature"]
        )  # at the limit it is looked at

    def test_a_huge_file_on_disk_is_not_read(self):
        path = self.dir / "huge.tar"
        with open(path, "wb") as handle:
            handle.truncate(3 * 1024**3)  # sparse: it costs no disk
        (self.dir / "huge.tar.sig").write_text("x")
        secret = self.write("s", PUBLIC)
        real_read = os.read

        def spy(fd, n):
            if os.fstat(fd).st_size > eb.MAX_BUNDLE:
                raise AssertionError("the huge file was read")
            return real_read(fd, n)

        with mock.patch.object(eb.os, "read", spy):
            code, _out, err = run(["verify", str(path), "--public-key-file", secret], ON)
        self.assertEqual(code, 1)
        self.assertIn("larger than 1 MiB", err)

    def test_a_huge_signature_file_is_refused_unread(self):
        tar = self.write("a.tar", b"x")
        sig = self.dir / "a.tar.sig"
        with open(sig, "wb") as handle:
            handle.truncate(10 * 1024**2)
        secret = self.write("s", SECRET)
        self.assertEqual(run(["verify", tar, "--public-key-file", secret], ON)[0], 2)

    def test_input_files_over_their_limits_are_refused_on_build(self):
        files = self.inputs()
        out = str(self.dir / "out.tar")
        policy = self.write("big.toml", policy_text() + b"#" + b"x" * (256 * 1024))
        code, _, _err = run(
            [
                "build",
                "--profile",
                files["profile"],
                "--policy",
                policy,
                "--org-key",
                files["key"],
                "--bundle-version",
                "1",
                "--out",
                out,
                "--secret-file",
                files["secret"],
            ],
            ON,
        )
        self.assertEqual(code, 2)
        self.assertFalse(Path(out).exists() or Path(out + ".sig").exists())


# --- the content ----------------------------------------------------------------------------------


def with_files(**changes: bytes) -> tuple[bytes, str]:
    """A signed archive made from the good files with some of them replaced."""
    base = build()
    files = dict(eb.verify_bundle(base.tar, base.sig, PUBLIC).bundle.files)
    for name, data in changes.items():
        files[name.replace("_", ".")] = data
    return signed(eb._make_tar(files))


@needs_d174
class Content(unittest.TestCase):
    def test_a_good_archive_made_by_hand_passes(self):
        self.assertTrue(verify(*with_files()).ok)

    def test_manifest_faults(self):
        good = eb._manifest_text("example-org", 3)
        cases = {
            "format 2": good.replace(b"format = 1", b"format = 2"),
            "format true": good.replace(b"format = 1", b"format = true"),
            "no version": b'format = 1\norg_id = "example-org"\n',
            "version 0": good.replace(b"= 3", b"= 0"),
            "version big": good.replace(b"= 3", b"= 2147483648"),
            "version text": good.replace(b"= 3", b'= "3"'),
            "version true": good.replace(b"= 3", b"= true"),
            "version float": good.replace(b"= 3", b"= 3.0"),
            "unknown key": good + b"x = 1\n",
            "org missing": b"format = 1\nbundle_version = 3\n",
            "org empty": good.replace(b'"example-org"', b'""'),
            "other org": eb._manifest_text("other-org", 3),
            "not toml": b"\x00\x01",
            "deep": b"a = " + b"[" * 8000,
        }
        for label, data in cases.items():
            result = verify(*with_files(manifest_toml=data))
            self.assertFalse(result.ok, label)
            self.assertTrue(
                all(c in ("content",) for c in codes(result)), (label, result.problems)
            )

    def test_profile_policy_and_key_faults_in_a_signed_archive(self):
        for label, change in {
            "profile of another org": {"profile_toml": profile_text("other-org")},
            "policy of another org": {"policy_toml": policy_text("other-org")},
            "bad profile": {"profile_toml": b"role = 1"},
            "bad policy": {
                "policy_toml": policy_text().replace(b"value = 5", b"value = 0")
            },
            "path in a policy": {
                "policy_toml": policy_text()
                + b'\n[policy.x]\nkind = "vpn_required"\nvalue = "/etc/../x"\nenforce = true\n'
            },
            "empty key": {"org_key": b""},
            "private key": {"org_key": b"-----BEGIN RSA PRIVATE " + b"KEY-----\n"},
        }.items():
            self.assertFalse(verify(*with_files(**change)).ok, label)

    def test_the_problems_are_listed_with_their_line_and_are_plain_text(self):
        result = verify(
            *with_files(policy_toml=policy_text().replace(b"value = 5", b"value = 0"))
        )
        text = " ".join(p.message for p in result.problems)
        self.assertIn("policy.toml, line", text)
        for p in result.problems:
            self.assertTrue(p.message.isprintable(), p.message)

    def test_hostile_text_in_a_policy_is_escaped_in_the_message(self):
        evil = policy_text().replace(b"Office rule", "a\u202eb\x1b[31m".encode())
        result = verify(*with_files(policy_toml=evil))
        for p in result.problems:
            self.assertTrue(p.message.isprintable(), repr(p.message))

    def test_without_d174_it_refuses_and_says_so_and_never_skips_the_check(self):
        built = build()
        with mock.patch.object(eb, "vilna_policy", None):
            result = verify(built.tar, built.sig)
            again = eb.build_bundle(profile_text(), policy_text(), KEY, 1, SECRET)
        for res in (result, again):
            self.assertFalse(res.ok)
            self.assertEqual(codes(res), ["dependency"])
            self.assertIn("D174", res.problems[0].message)
        self.assertIsNone(result.bundle)

    def test_a_policy_with_only_warnings_passes_and_the_warnings_are_kept(self):
        dup = (
            policy_text()
            + b'\n[policy.apps]\nkind = "allowed_flatpaks"\nvalue = ["org.example.App", "org.example.App"]\nenforce = true\n'
        )
        result = verify(*with_files(policy_toml=dup))
        self.assertTrue(result.ok, result.problems)
        self.assertTrue(any(p.warning for p in result.problems))


# --- the rollback rule ----------------------------------------------------------------------------


@needs_d174
class Rollback(Tmp):
    def test_a_lower_version_is_refused_an_equal_or_higher_one_passes(self):
        b3 = build(3)
        self.assertTrue(verify(b3.tar, b3.sig, last_version=2).ok)
        self.assertTrue(verify(b3.tar, b3.sig, last_version=3).ok)
        low = verify(b3.tar, b3.sig, last_version=4)
        self.assertEqual(codes(low), ["rollback"])
        self.assertIsNone(low.bundle)
        self.assertEqual(
            codes(verify(b3.tar, b3.sig, last_version=2**31 - 1)), ["rollback"]
        )

    def test_another_organisation_than_the_last_one_is_refused(self):
        b = build(9, "example-org")
        self.assertTrue(
            verify(b.tar, b.sig, last_org_id="example-org", last_version=1).ok
        )
        self.assertEqual(
            codes(verify(b.tar, b.sig, last_org_id="other-org", last_version=1)),
            ["rollback"],
        )

    def test_the_signature_comes_before_the_rollback_rule(self):
        b = build(1)
        self.assertEqual(
            codes(verify(b.tar, b.sig, OTHER, last_version=99)), ["signature"]
        )

    def test_the_command_line_min_version_and_state(self):
        files = self.cli_build(5)
        secret = ["--public-key-file", files["public"]]
        self.assertEqual(
            run(["verify", files["tar"], *secret, "--min-version", "5"], ON)[0], 0
        )
        self.assertEqual(
            run(["verify", files["tar"], *secret, "--min-version", "6"], ON)[0], 1
        )
        for version, org, want in (
            (4, "example-org", 0),
            (5, "example-org", 0),
            (6, "example-org", 1),
            (1, "other-org", 1),
        ):
            state = self.write(
                f"st{version}{org}",
                json.dumps({"org_id": org, "bundle_version": version}).encode(),
            )
            self.assertEqual(
                run(["verify", files["tar"], *secret, "--state", state], ON)[0],
                want,
                (version, org),
            )
        state = self.write(
            "st-and-min",
            json.dumps({"org_id": "example-org", "bundle_version": 2}).encode(),
        )
        self.assertEqual(
            run(
                [
                    "verify",
                    files["tar"],
                    *secret,
                    "--state",
                    state,
                    "--min-version",
                    "9",
                ],
                ON,
            )[0],
            1,
        )

    def test_the_higher_of_the_state_and_min_version_counts(self):
        files = self.cli_build(5)
        secret = ["--public-key-file", files["public"]]
        state = self.write("hi", b'{"org_id": "example-org", "bundle_version": 9}')
        self.assertEqual(
            run(
                [
                    "verify",
                    files["tar"],
                    *secret,
                    "--state",
                    state,
                    "--min-version",
                    "2",
                ],
                ON,
            )[0],
            1,
        )

    def test_a_bad_state_file_is_exit_2(self):
        files = self.cli_build()
        secret = ["--public-key-file", files["public"]]
        bad = [
            b"",
            b"not json",
            b"[]",
            b'{"org_id": "x"}',
            b'{"org_id": "example-org", "bundle_version": "1"}',
            b'{"org_id": "example-org", "bundle_version": 0}',
            b'{"org_id": "example-org", "bundle_version": true}',
            b'{"org_id": "example-org", "bundle_version": 1, "x": 1}',
            b"[" * 5000,
            b'{"org_id": "", "bundle_version": 1}',
        ]
        for i, data in enumerate(bad):
            state = self.write(f"bad{i}", data)
            self.assertEqual(
                run(["verify", files["tar"], *secret, "--state", state], ON)[0],
                2,
                data[:30],
            )
        self.assertEqual(
            run(["verify", files["tar"], *secret, "--min-version", "0"], ON)[0], 2
        )

    def test_verify_never_writes_the_state(self):
        files = self.cli_build(5)
        state = self.write("state", b'{"org_id": "example-org", "bundle_version": 1}')
        before = Path(state).read_bytes()
        run(
            [
                "verify",
                files["tar"],
                "--public-key-file",
                files["public"],
                "--state",
                state,
            ],
            ON,
        )
        self.assertEqual(Path(state).read_bytes(), before)


# --- extracting -----------------------------------------------------------------------------------


@needs_d174
class Extract(Tmp):
    def bundle(self) -> eb.Bundle:
        built = build()
        return verify(built.tar, built.sig).bundle

    def test_the_four_files_are_written_privately_into_a_new_folder(self):
        dest = self.dir / "out"
        names = eb.extract_bundle(self.bundle(), str(dest))
        self.assertEqual(sorted(names), sorted(eb.ALLOWED_NAMES))
        self.assertEqual(
            sorted(p.name for p in dest.iterdir()), sorted(eb.ALLOWED_NAMES)
        )
        self.assertEqual(stat.S_IMODE(dest.stat().st_mode), 0o700)
        for p in dest.iterdir():
            self.assertEqual(stat.S_IMODE(p.stat().st_mode), 0o600)
            self.assertEqual(p.read_bytes(), self.bundle().files[p.name])

    def test_an_existing_folder_a_link_and_a_missing_parent_are_refused(self):
        (self.dir / "there").mkdir()
        (self.dir / "ln").symlink_to(self.dir / "there")
        for dest in (
            self.dir / "there",
            self.dir / "ln",
            self.dir / "no" / "such" / "dir",
        ):
            with self.assertRaises(eb.InputError):
                eb.extract_bundle(self.bundle(), str(dest))
        self.assertEqual(list((self.dir / "there").iterdir()), [])

    def test_a_name_that_leaves_the_folder_is_refused_before_anything_is_made(self):
        good = self.bundle()
        for name in ("../evil", "/abs", "a/b", "..", ".", "\\x", "other.toml"):
            bad = eb.Bundle(
                good.org_id,
                good.version,
                {**dict(good.files), name: b"x"},
                good.policy,
                good.profile,
            )
            dest = self.dir / "o"
            with self.assertRaises(eb.InputError, msg=name):
                eb.extract_bundle(bad, str(dest))
            self.assertFalse(dest.exists())
        self.assertEqual(sorted(p.name for p in self.dir.iterdir()), [])

    def test_a_file_placed_in_the_way_is_not_followed(self):
        # the folder is new, so nothing can be in it; but a link planted by another process
        # between mkdir and the write is met by O_EXCL | O_NOFOLLOW and the whole folder is removed
        dest = self.dir / "race"
        target = self.dir / "target"
        real_open = os.open

        def planting(path, flags, mode=0o777, *, dir_fd=None):
            if dir_fd is not None and path == "policy.toml":
                os.symlink(target, path, dir_fd=dir_fd)
            return real_open(path, flags, mode, dir_fd=dir_fd)

        with (
            mock.patch.object(eb.os, "open", planting),
            self.assertRaises(eb.InputError),
        ):
            eb.extract_bundle(self.bundle(), str(dest))
        self.assertFalse(target.exists())
        # what the tool wrote is removed again; only the link planted by the "other process" is left
        # (the tool did not make it, so it does not delete it), and nothing was written through it
        self.assertEqual([p.name for p in dest.iterdir() if not p.is_symlink()], [])

    def test_a_folder_swapped_for_a_link_after_it_was_made_is_not_followed(self):
        dest, elsewhere = self.dir / "swap", self.dir / "elsewhere"
        elsewhere.mkdir()
        real_mkdir = os.mkdir

        def swapping(path, mode=0o777):
            real_mkdir(path, mode)
            os.rmdir(path)
            os.symlink(elsewhere, path)

        with (
            mock.patch.object(eb.os, "mkdir", swapping),
            self.assertRaises(eb.InputError),
        ):
            eb.extract_bundle(self.bundle(), str(dest))
        self.assertEqual(list(elsewhere.iterdir()), [])

    def test_a_file_that_is_already_there_is_never_overwritten(self):
        dest = self.dir / "taken"
        real_open = os.open

        def planting(path, flags, mode=0o777, *, dir_fd=None):
            if dir_fd is not None and path == "profile.toml":
                fd = real_open(path, os.O_WRONLY | os.O_CREAT, 0o600, dir_fd=dir_fd)
                os.write(fd, b"old")
                os.close(fd)
            return real_open(path, flags, mode, dir_fd=dir_fd)

        with (
            mock.patch.object(eb.os, "open", planting),
            self.assertRaises(eb.InputError),
        ):
            eb.extract_bundle(self.bundle(), str(dest))
        self.assertEqual((dest / "profile.toml").read_bytes(), b"old")

    def test_a_failed_write_removes_what_it_wrote(self):
        dest = self.dir / "half"
        real_open = os.open
        seen = []

        def failing(path, flags, mode=0o777, *, dir_fd=None):
            if dir_fd is not None:
                seen.append(path)
                if len(seen) == 3:
                    raise OSError(28, "No space left on device")
            return real_open(path, flags, mode, dir_fd=dir_fd)

        with (
            mock.patch.object(eb.os, "open", failing),
            self.assertRaises(eb.InputError),
        ):
            eb.extract_bundle(self.bundle(), str(dest))
        self.assertFalse(dest.exists())


# --- the command line -----------------------------------------------------------------------------


@needs_d174
class Command(Tmp):
    def test_build_then_verify(self):
        files = self.cli_build(4)
        tar = Path(files["tar"])
        self.assertEqual(stat.S_IMODE(tar.stat().st_mode), 0o600)
        self.assertEqual(
            stat.S_IMODE(Path(files["tar"] + ".sig").stat().st_mode), 0o600
        )
        code, out, err = run(
            ["verify", files["tar"], "--public-key-file", files["public"]], ON
        )
        self.assertEqual((code, err), (0, ""))
        for text in (
            "organisation: example-org",
            "bundle version: 4",
            "policies: 2",
            ": ok",
        ):
            self.assertIn(text, out)

    def test_verify_json(self):
        files = self.cli_build(4)
        code, out, _ = run(
            ["verify", files["tar"], "--public-key-file", files["public"], "--json"], ON
        )
        self.assertEqual(code, 0)
        data = json.loads(out)
        self.assertEqual(
            (data["ok"], data["org_id"], data["bundle_version"], data["problems"]),
            (True, "example-org", 4, []),
        )
        Path(files["tar"]).write_bytes(Path(files["tar"]).read_bytes()[:-1] + b"x")
        code, out, _ = run(
            ["verify", files["tar"], "--public-key-file", files["public"], "--json"], ON
        )
        data = json.loads(out)
        self.assertEqual(
            (code, data["ok"], data["problems"][0]["code"]), (1, False, "signature")
        )

    def test_exit_1_for_a_forged_bundle_and_nothing_is_extracted(self):
        files = self.cli_build()
        Path(files["tar"] + ".sig").write_text(
            f"{eb.SIG_MAGIC} {eb.SIG_SCHEME} {eb.SIG_ALG} " + "0" * 128 + "\n"
        )
        dest = self.dir / "dest"
        code, out, err = run(
            [
                "verify",
                files["tar"],
                "--public-key-file",
                files["public"],
                "--extract",
                str(dest),
            ],
            ON,
        )
        self.assertEqual(code, 1)
        self.assertIn("signature does not match", err)
        self.assertEqual(out, "")
        self.assertFalse(dest.exists())

    def test_extract_through_the_command_line(self):
        files = self.cli_build()
        dest = self.dir / "dest"
        self.assertEqual(
            run(
                [
                    "verify",
                    files["tar"],
                    "--public-key-file",
                    files["public"],
                    "--extract",
                    str(dest),
                ],
                ON,
            )[0],
            0,
        )
        self.assertEqual(
            sorted(p.name for p in dest.iterdir()), sorted(eb.ALLOWED_NAMES)
        )
        code, _, _err = run(
            [
                "verify",
                files["tar"],
                "--public-key-file",
                files["public"],
                "--extract",
                str(dest),
            ],
            ON,
        )
        self.assertEqual(code, 2)  # the folder exists now

    def test_a_missing_signature_file_or_bundle_is_exit_2(self):
        files = self.cli_build()
        os.unlink(files["tar"] + ".sig")
        self.assertEqual(
            run(["verify", files["tar"], "--public-key-file", files["public"]], ON)[0], 2
        )
        self.assertEqual(
            run(
                [
                    "verify",
                    str(self.dir / "none.tar"),
                    "--public-key-file",
                    files["public"],
                ],
                ON,
            )[0],
            2,
        )
        self.assertEqual(
            run(["verify", str(self.dir), "--public-key-file", files["public"]], ON)[0], 2
        )

    def test_the_signature_may_be_given_by_name_and_a_link_is_not_followed(self):
        files = self.cli_build()
        other = str(self.dir / "elsewhere.sig")
        os.rename(files["tar"] + ".sig", other)
        secret = ["--public-key-file", files["public"]]
        self.assertEqual(
            run(["verify", files["tar"], *secret, "--sig", other], ON)[0], 0
        )
        (self.dir / "enroll.tar.sig").symlink_to(other)
        self.assertEqual(run(["verify", files["tar"], *secret], ON)[0], 2)
        (self.dir / "tar-link").symlink_to(files["tar"])
        self.assertEqual(
            run(["verify", str(self.dir / "tar-link"), *secret, "--sig", other], ON)[0],
            2,
        )

    def test_build_never_overwrites_and_leaves_nothing_half_done(self):
        files = self.cli_build()
        args = [
            "build",
            "--profile",
            files["profile"],
            "--policy",
            files["policy"],
            "--org-key",
            files["key"],
            "--bundle-version",
            "9",
            "--secret-file",
            files["secret"],
        ]
        before = Path(files["tar"]).read_bytes()
        self.assertEqual(run([*args, "--out", files["tar"]], ON)[0], 2)
        self.assertEqual(Path(files["tar"]).read_bytes(), before)
        # a signature file already in the way: the archive just written is taken back
        out = str(self.dir / "second.tar")
        Path(out + ".sig").write_text("in the way")
        self.assertEqual(run([*args, "--out", out], ON)[0], 2)
        self.assertFalse(Path(out).exists())
        self.assertEqual(Path(out + ".sig").read_text(), "in the way")

    def test_a_bad_policy_is_exit_1_and_writes_nothing(self):
        files = self.inputs()
        Path(files["policy"]).write_bytes(
            policy_text().replace(b"value = 5", b"value = 0")
        )
        out = str(self.dir / "o.tar")
        code, _, err = run(
            [
                "build",
                "--profile",
                files["profile"],
                "--policy",
                files["policy"],
                "--org-key",
                files["key"],
                "--bundle-version",
                "1",
                "--out",
                out,
                "--secret-file",
                files["secret"],
            ],
            ON,
        )
        self.assertEqual(code, 1)
        self.assertIn("policy.toml, line", err)
        self.assertFalse(Path(out).exists())

    def test_a_version_that_is_not_a_number_is_exit_2(self):
        files = self.inputs()
        with contextlib.redirect_stderr(io.StringIO()):
            code = eb.main(
                [
                    "build",
                    "--profile",
                    files["profile"],
                    "--policy",
                    files["policy"],
                    "--org-key",
                    files["key"],
                    "--bundle-version",
                    "x",
                    "--out",
                    "o",
                    "--secret-file",
                    files["secret"],
                ],
                ON,
            )
        self.assertEqual(code, 2)
        for v in ("0", "-5", str(2**31)):
            code, _, _ = run(
                [
                    "build",
                    "--profile",
                    files["profile"],
                    "--policy",
                    files["policy"],
                    "--org-key",
                    files["key"],
                    "--bundle-version",
                    v,
                    "--out",
                    str(self.dir / f"o{v}.tar"),
                    "--secret-file",
                    files["secret"],
                ],
                ON,
            )
            self.assertEqual(code, 1, v)

    def test_without_d174_the_command_line_is_exit_2(self):
        files = self.cli_build()
        with mock.patch.object(eb, "vilna_policy", None):
            code, _, err = run(
                ["verify", files["tar"], "--public-key-file", files["public"]], ON
            )
        self.assertEqual(code, 2)
        self.assertIn("D174", err)

    def test_the_secret_is_never_printed(self):
        files = self.cli_build()
        seen = []
        for argv, env in (
            (["verify", files["tar"], "--public-key-file", files["public"]], ON),
            (["verify", files["tar"], "--public-key-file", files["public"], "--json"], ON),
            (["verify", files["tar"]], {**ON, eb.ENV_SECRET: OTHER.decode()}),
            (["verify", files["tar"], "--secret-file", self.write("weak", b"abc")], ON),
            (
                [
                    "verify",
                    files["tar"],
                    "--secret-file",
                    self.write("short", OTHER[:20]),
                ],
                ON,
            ),
        ):
            _code, out, err = run(argv, env)
            seen.append(out + err)
        for text in seen:
            self.assertNotIn(SECRET.decode(), text)
            self.assertNotIn(OTHER.decode(), text)
            self.assertNotIn(OTHER[:20].decode(), text)

    def test_names_in_messages_are_escaped(self):
        code, _out, err = run(
            [
                "verify",
                "a\u202eb\x1b[31m.tar",
                "--secret-file",
                self.write("s", SECRET),
            ],
            ON,
        )
        self.assertEqual(code, 2)
        self.assertTrue(err.replace("\n", "").isprintable(), repr(err))
        self.assertNotIn("\x1b", err)
        self.assertNotIn("\u202e", err)


# --- random damage --------------------------------------------------------------------------------


@needs_d174
class Mutations(unittest.TestCase):
    def test_a_damaged_archive_without_a_new_signature_always_fails_on_the_signature(
        self,
    ):
        built = build()
        rng = random.Random(177)
        boom = AssertionError("read before the signature")
        with mock.patch.object(eb.tarfile, "open", side_effect=boom):
            for _ in range(300):
                tar = bytearray(built.tar)
                for _ in range(rng.randint(1, 4)):
                    tar[rng.randrange(len(tar))] = rng.randrange(256)
                if bytes(tar) == built.tar:
                    continue
                self.assertEqual(codes(verify(bytes(tar), built.sig)), ["signature"])

    def test_a_damaged_archive_with_a_good_signature_never_crashes_and_what_passes_is_sound(
        self,
    ):
        built = build()
        rng = random.Random(1770)
        started = time.monotonic()
        passed = 0
        for _ in range(500):
            tar = bytearray(built.tar)
            for _ in range(rng.randint(1, 5)):
                spot = rng.choice(
                    (
                        rng.randrange(len(tar)),
                        rng.randrange(0, 1600),
                        rng.randrange(0, 512),
                    )
                )
                tar[spot] = rng.choice(
                    (0, 0x2F, 0x2E, 0x30, 0x32, 0x31, rng.randrange(256))
                )
            tar = bytes(tar)
            result = verify(*signed(tar))
            if result.ok:
                passed += 1
                self.assertEqual(sorted(result.bundle.files), sorted(eb.ALLOWED_NAMES))
                self.assertEqual(result.bundle.org_id, result.bundle.policy.org_id)
                self.assertEqual(result.bundle.org_id, result.bundle.profile.org_id)
                self.assertTrue(1 <= result.bundle.version <= eb.MAX_VERSION)
        self.assertLess(time.monotonic() - started, 30)
        self.assertLess(passed, 500)  # damage in the data is found

    def test_random_bytes_and_cut_archives_never_crash(self):
        built = build()
        rng = random.Random(7)
        for n in range(0, len(built.tar), 97):
            result = verify(*signed(built.tar[:n]))
            self.assertFalse(result.ok and n < 1536)
        for _ in range(100):
            blob = rng.randbytes(rng.randrange(0, 3000))
            self.assertFalse(verify(*signed(blob)).ok)

    def test_good_bundles_of_many_shapes_pass(self):
        rng = random.Random(3)
        for _ in range(40):
            org = (
                "".join(
                    rng.choice("abcdefghij-_ 0123456789")
                    for _ in range(rng.randint(1, 30))
                ).strip("-_ ")
                or "x"
            )
            if org[0] in "-_ 0123456789":
                org = "o" + org
            built = build(rng.randint(1, 2**31 - 1), org)
            if built.ok:
                self.assertTrue(verify(built.tar, built.sig).ok, org)


# --- the source itself ----------------------------------------------------------------------------


class Source(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.path = TOOLS / "vilna_enroll_bundle.py"
        cls.text = cls.path.read_text()
        cls.tree = ast.parse(cls.text)

    def test_only_the_standard_library_and_d174_are_imported(self):
        allowed = {
            "argparse",
            "gettext",
            "io",
            "json",
            "os",
            "re",
            "secrets",
            "stat",
            "sys",
            "tarfile",
            "tomllib",
            "unicodedata",
            "collections",
            "dataclasses",
            "__future__",
            "vilna_policy",
            "vilna_ed25519",
        }
        found = set()
        for node in ast.walk(self.tree):
            if isinstance(node, ast.Import):
                found |= {a.name.split(".")[0] for a in node.names}
            elif isinstance(node, ast.ImportFrom):
                found.add((node.module or "").split(".")[0])
        self.assertLessEqual(found, allowed, found - allowed)

    def test_it_starts_no_program_and_opens_no_network_and_extracts_nothing_with_tarfile(
        self,
    ):
        for word in (
            "subprocess",
            "socket",
            "urllib",
            "http",
            "ctypes",
            "pickle",
            "marshal",
            "eval(",
            "exec(",
            "os.system",
            "os.popen",
            "shutil",
            "extractall",
            "extract(",
            "input(",
            "chmod(",
            "os.remove",
            "rmtree",
        ):
            self.assertNotIn(
                word,
                self.text.replace("os.unlink", "").replace("def extract_bundle", ""),
                word,
            )

    def test_every_message_key_is_a_constant_english_string(self):
        calls = [
            n
            for n in ast.walk(self.tree)
            if isinstance(n, ast.Call)
            and isinstance(n.func, ast.Name)
            and n.func.id == "_"
        ]
        self.assertGreater(len(calls), 40)
        for call in calls:
            self.assertEqual(len(call.args), 1)
            self.assertIsInstance(call.args[0], ast.Constant, ast.dump(call)[:80])

    def test_there_is_no_option_that_takes_a_secret(self):
        parser = eb._parser()
        options = set()
        stack = [parser]
        while stack:
            p = stack.pop()
            for action in p._actions:
                options |= set(action.option_strings)
                stack.extend(
                    getattr(action, "choices", {}).values()
                    if hasattr(action, "choices") and isinstance(action.choices, dict)
                    else []
                )
        self.assertTrue(options)
        for opt in options:
            self.assertNotIn(
                opt, ("--secret", "--key", "--password", "--token", "--secret-value")
            )
        self.assertIn("--secret-file", options)

    def test_the_old_shared_secret_scheme_is_gone_from_the_source(self):
        for word in ("hmac", "hashlib", "compare_digest"):
            self.assertNotIn(word, self.text.replace("(HMAC with a shared secret)", ""))
        doc = ast.get_docstring(self.tree)
        for word in ("Ed25519", "PRIVATE", "PUBLIC", "not constant time"):
            self.assertIn(word, doc)
        self.assertNotIn("TEMPORARY", doc)

    def test_no_secret_or_key_is_written_in_the_source_or_in_this_test(self):
        import re

        for text in (self.text, Path(__file__).read_text()):
            self.assertIsNone(re.search(r"[0-9a-fA-F]{40,}", text))
            self.assertIsNone(re.search(r"-----BEGIN [A-Z ]*PRIVATE KEY-----", text))

    def test_the_public_api(self):
        for name in eb.__all__:
            self.assertTrue(hasattr(eb, name), name)
        self.assertEqual(
            sorted(eb.ALLOWED_NAMES),
            ["manifest.toml", "org.key", "policy.toml", "profile.toml"],
        )

    def test_the_tool_is_executable_and_prints_help_as_a_script(self):
        self.assertTrue(os.access(self.path, os.X_OK))
        done = subprocess.run(
            [sys.executable, str(self.path), "--help"],
            check=False,
            capture_output=True,
            text=True,
            timeout=60,
        )
        self.assertEqual(done.returncode, 0)
        self.assertIn("build", done.stdout)

    def test_the_limits_agree_with_d174(self):
        if HAVE_D174:
            self.assertEqual(eb.FILE_LIMITS["policy.toml"], eb.vilna_policy.MAX_BYTES)
        self.assertLess(eb.MAX_TOTAL + 4 * 1024 + 1024, eb.MAX_BUNDLE)


if __name__ == "__main__":
    unittest.main()
