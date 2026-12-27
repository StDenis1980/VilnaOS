#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Tests for tools/support_bundle.py (D287). Invented fixtures in temporary folders only.

Values that look like secrets or personal data are built from pieces at run time,
so the repository checks for secrets and personal data see nothing real.
"""

from __future__ import annotations

import ast
import contextlib
import hashlib
import io
import os
import socket
import stat
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.dont_write_bytecode = True

import support_bundle as sb  # noqa: E402

TOOL = HERE / "support_bundle.py"

RLO = "\u202e"
ZWSP = "\u200b"
ESC = "\x1b"


def email() -> str:
    return "olena" + "@" + "mailbox" + ".example"


def phone() -> str:
    return "+" + "380" + " 67 " + "123" + " 4567"


def public_ip() -> str:
    return ".".join(["8", "8", "4", "4"])


def ipv6() -> str:
    return "2001" + ":db8" + "::" + "1"


def mac() -> str:
    return ":".join(["aa", "bb", "cc", "dd", "ee", "11"])


def uuid() -> str:
    return "-".join(["123e4567", "e89b", "12d3", "a456", "426614174000"])


def iban() -> str:
    return " ".join(["ES91", "2100", "0418", "4502", "0005", "1332"])


def card() -> str:
    return " ".join(["4111", "1111", "1111", "1111"])


def gh_token() -> str:
    return "gh" + "p_" + "A1b2C3d4E5f6G7h8I9j0K1l2M3n4O5p6Q7r8"


def bearer() -> str:
    return "Bea" + "rer " + "abc123DEF456ghi789"


def pem() -> str:
    begin = "-----" + "BEGIN OPENSSH PRIVATE KEY" + "-----"
    end = "-----" + "END OPENSSH PRIVATE KEY" + "-----"
    return "\n".join([begin, "b3BlbnNzaC1rZXktdjEAAAAABG5vbmUAAAAEbm9uZQ==", end])


def url_creds() -> str:
    return "https://" + "alice" + ":" + "pw12345" + "@" + "example.org/x"


def home() -> str:
    return "/" + "home/" + "olena"


class TtyInput(io.StringIO):
    def isatty(self) -> bool:
        return True


class Fixture:
    def __init__(self, files: dict[str, bytes | str]) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.src = self.root / "fixture"
        self.src.mkdir()
        for rel, data in files.items():
            path = self.src / rel
            path.parent.mkdir(parents=True, exist_ok=True)
            if isinstance(data, str):
                data = data.encode("utf-8")
            path.write_bytes(data)

    def cleanup(self) -> None:
        self.tmp.cleanup()


def run(
    args: list[str], env: dict[str, str] | None = None, stdin: io.StringIO | None = None
) -> tuple[int, str, str]:
    out, err = io.StringIO(), io.StringIO()
    full_env = {"PATH": os.environ.get("PATH", "")}
    if env:
        full_env.update(env)
    with (
        mock.patch.dict(os.environ, full_env, clear=True),
        contextlib.redirect_stdout(out),
        contextlib.redirect_stderr(err),
        mock.patch.object(sys, "stdin", stdin if stdin is not None else io.StringIO()),
    ):
        code = sb.main(args)
    return code, out.getvalue(), err.getvalue()


def sample_files() -> dict[str, str]:
    log = "\n".join(
        [
            f"user olena in {home()} wrote to {email()}",
            f"from {public_ip()} and {ipv6()} mac {mac()} phone {phone()}",
            f"uuid {uuid()} iban {iban()} card {card()}",
            f"Authorization: {bearer()}",
            "pass" + "word=" + "hunter2" + "secret",
            "Cookie: sid=zzz999",
            f"url {url_creds()}",
            f"token {gh_token()}",
            pem(),
            "hostname=mybox serial: SN12345",
            "win C:" + "\\" + "Users\\bob\\file.txt",
            "date 2026-12-25 version 1.2.3.4.5",
            "",
        ]
    )
    return {
        "etc/os-release": 'NAME="Vilna OS"\nVERSION_ID="0.1"\n',
        "proc/version": "Linux version 6.12.0-test\n",
        "versions/components.txt": "gloxi 0.2.0\nsandro 0.1.0\n",
        "var/log/messages.log": log,
        "notes.txt": "not collected\n",
    }


class Base(unittest.TestCase):
    def setUp(self) -> None:
        self.fx = Fixture(sample_files())
        self.addCleanup(self.fx.cleanup)
        self.src = str(self.fx.src)

    def preview(self, *extra: str) -> tuple[int, str, str]:
        return run(["--enable", "--source", self.src, *extra])


class TestFlagAndArgs(Base):
    def test_off_by_default(self) -> None:
        code, out, err = run(["--source", self.src])
        self.assertEqual(code, 2)
        self.assertEqual(out, "")
        self.assertIn("off", err)

    def test_env_flag_enables(self) -> None:
        code, out, _ = run(["--source", self.src], env={"VILNA_SUPPORT_BUNDLE": "1"})
        self.assertEqual(code, 0)
        self.assertIn("# Vilna OS support bundle", out)

    def test_env_flag_other_value_is_off(self) -> None:
        code, _, _ = run(["--source", self.src], env={"VILNA_SUPPORT_BUNDLE": "0"})
        self.assertEqual(code, 2)

    def test_missing_source(self) -> None:
        code, _, _ = run(["--enable"])
        self.assertEqual(code, 2)

    def test_unknown_argument(self) -> None:
        code, _, _ = run(["--enable", "--source", self.src, "--bogus"])
        self.assertEqual(code, 2)

    def test_help_exits_zero(self) -> None:
        code, out, _ = run(["--help"])
        self.assertEqual(code, 0)
        self.assertIn("--source", out)

    def test_yes_without_save(self) -> None:
        code, _, err = self.preview("--yes")
        self.assertEqual(code, 2)
        self.assertIn("--save", err)

    def test_no_preview_without_confirmation(self) -> None:
        code, _, _ = self.preview("--no-preview")
        self.assertEqual(code, 2)

    def test_yes_and_confirm_file_together(self) -> None:
        code, _, _ = self.preview(
            "--save", str(self.fx.root / "b.md"), "--yes", "--confirm-file", "x"
        )
        self.assertEqual(code, 2)

    def test_empty_mask_value(self) -> None:
        code, _, _ = self.preview("--mask-user", " ")
        self.assertEqual(code, 2)

    def test_bad_max_file_bytes(self) -> None:
        code, _, _ = self.preview("--max-file-bytes", "0")
        self.assertEqual(code, 2)


class TestPreview(Base):
    def test_preview_prints_full_bundle_and_saves_nothing(self) -> None:
        before = sorted(p.name for p in self.fx.root.iterdir())
        code, out, _ = self.preview()
        self.assertEqual(code, 0)
        for part in ('NAME="Vilna OS"', "Linux version 6.12.0-test", "gloxi 0.2.0", "sandro 0.1.0"):
            self.assertIn(part, out)
        self.assertIn("===== BEGIN var/log/messages.log =====", out)
        self.assertIn("===== END var/log/messages.log =====", out)
        self.assertIn("----- end of preview:", out)
        self.assertEqual(before, sorted(p.name for p in self.fx.root.iterdir()))

    def test_unknown_files_are_skipped_not_read(self) -> None:
        _, out, err = self.preview()
        self.assertNotIn("not collected", out)
        self.assertIn("Skipped files (not known version or log files): 1", out)
        self.assertIn("skipped", err)

    def test_deterministic(self) -> None:
        self.assertEqual(self.preview()[1], self.preview()[1])

    def test_preview_digest_matches_bundle(self) -> None:
        _, out, _ = self.preview()
        bundle = sb.build_bundle(self.src)
        self.assertTrue(out.startswith(bundle.text))
        self.assertIn(hashlib.sha256(bundle.text.encode()).hexdigest(), out)

    def test_long_log_is_not_truncated(self) -> None:
        lines = [f"line number {i} of the log" for i in range(5000)]
        (self.fx.src / "var/log/big.log").write_text("\n".join(lines) + "\n")
        _, out, _ = self.preview()
        for i in (0, 2500, 4999):
            self.assertIn(f"line number {i} of the log", out)


class TestMasking(Base):
    def masked(self, *extra: str) -> str:
        code, out, err = self.preview(*extra)
        self.assertEqual(code, 0, err)
        return out + err

    def test_each_category_is_masked(self) -> None:
        text = self.masked()
        for secret in (
            email(),
            phone(),
            public_ip(),
            ipv6(),
            mac(),
            uuid(),
            iban(),
            card(),
            gh_token(),
            "abc123DEF456ghi789",
            "hunter2" + "secret",
            "sid=zzz999",
            "pw12345",
            "b3BlbnNzaC1rZXktdjEAAAAABG5vbmUAAAAEbm9uZQ==",
            "olena",
            "bob",
            "mybox",
            "SN12345",
        ):
            self.assertNotIn(secret, text, secret)

    def test_placeholders_present(self) -> None:
        text = self.masked()
        for placeholder in (
            "[EMAIL_1]",
            "[PHONE_1]",
            "[IPV4_1]",
            "[IPV6_1]",
            "[MAC_1]",
            "[UUID_1]",
            "[IBAN_1]",
            "[CARD_1]",
            "[TOKEN_1]",
            "[AUTH_HEADER_1]",
            "[COOKIE_1]",
            "[URL_CREDENTIALS_1]",
            "[PRIVATE_KEY_1]",
            "/home/[HOME_USER_1]",
            "C:" + "\\" + "Users\\[HOME_USER_2]",
            "hostname=[HOSTNAME_1]",
            "serial: [SERIAL_1]",
        ):
            self.assertIn(placeholder, text, placeholder)

    def test_summary_counts(self) -> None:
        bundle = sb.build_bundle(self.src)
        for category in ("email", "phone", "ipv4", "mac", "uuid", "iban", "card", "private_key"):
            self.assertGreaterEqual(bundle.counts[category], 1, category)

    def test_same_value_same_number(self) -> None:
        (self.fx.src / "logs").mkdir()
        (self.fx.src / "logs/b.log").write_text(email().upper() + "\n")
        text = self.masked()
        self.assertEqual(text.count("[EMAIL_1]"), 3)  # header example + 2
        self.assertNotIn("[EMAIL_2]", text)

    def test_dates_and_versions_stay(self) -> None:
        text = self.masked()
        self.assertIn("date 2026-12-25 version 1.2.3.4.5", text)

    def test_configured_user_hostname_serial(self) -> None:
        (self.fx.src / "logs").mkdir()
        (self.fx.src / "logs/c.log").write_text("olena on mybox with SN12345\n")
        text = self.masked(
            "--mask-user", "olena", "--mask-hostname", "mybox", "--mask-serial", "SN12345"
        )
        self.assertNotIn("olena", text)
        self.assertIn("[USER_1] on [HOSTNAME_", text)

    def test_card_without_luhn_stays(self) -> None:
        self.assertEqual(sb.Masker().mask("4111 1111 1111 1112"), "4111 1111 1111 1112")

    def test_home_variants(self) -> None:
        masker = sb.Masker()
        for path in ("/var/" + "home/petro", "/" + "Users/petro", "C:/" + "Users/petro"):
            self.assertNotIn("petro", masker.mask(path))

    def test_control_and_bidi_removed(self) -> None:
        (self.fx.src / "logs").mkdir()
        (self.fx.src / "logs/d.log").write_text(f"a{RLO}b{ZWSP}c{ESC}d\te\n", encoding="utf-8")
        text = self.masked()
        self.assertIn("abcd\te", text)
        for ch in (RLO, ZWSP, ESC):
            self.assertNotIn(ch, text)

    def test_hidden_email_with_zero_width_is_masked(self) -> None:
        hidden = "olena" + ZWSP + "@" + "mailbox.example"
        self.assertNotIn("olena", sb.Masker().mask(hidden.replace(ZWSP, "")))
        (self.fx.src / "logs").mkdir()
        (self.fx.src / "logs/e.log").write_text(hidden + "\n", encoding="utf-8")
        self.assertNotIn("olena", self.masked())


class TestSaving(Base):
    def target(self) -> str:
        return str(self.fx.root / "bundle.md")

    def test_save_without_confirmation_refused_when_not_a_terminal(self) -> None:
        code, out, err = self.preview("--save", self.target())
        self.assertEqual(code, 2)
        self.assertIn("# Vilna OS support bundle", out)
        self.assertIn("without confirmation", err)
        self.assertFalse(os.path.exists(self.target()))

    def test_save_with_yes_writes_previewed_bundle(self) -> None:
        _, preview, _ = self.preview()
        code, out, err = self.preview("--save", self.target(), "--yes")
        self.assertEqual(code, 0, err)
        self.assertEqual(out, preview)
        self.assertEqual(Path(self.target()).read_text(), sb.build_bundle(self.src).text)
        self.assertEqual(stat.S_IMODE(os.stat(self.target()).st_mode), 0o600)

    def test_interactive_yes_saves(self) -> None:
        code, out, _ = run(
            ["--enable", "--source", self.src, "--save", self.target()], stdin=TtyInput("yes\n")
        )
        self.assertEqual(code, 0)
        self.assertIn("===== END var/log/messages.log =====", out)
        self.assertTrue(os.path.exists(self.target()))

    def test_interactive_no_declines_with_code_1(self) -> None:
        code, _, err = run(
            ["--enable", "--source", self.src, "--save", self.target()], stdin=TtyInput("no\n")
        )
        self.assertEqual(code, 1)
        self.assertIn("not saved", err)
        self.assertFalse(os.path.exists(self.target()))

    def test_interactive_eof_declines(self) -> None:
        code, _, _ = run(
            ["--enable", "--source", self.src, "--save", self.target()], stdin=TtyInput("")
        )
        self.assertEqual(code, 1)
        self.assertFalse(os.path.exists(self.target()))

    def test_confirm_file_with_digest_saves(self) -> None:
        confirm = self.fx.root / "confirm.txt"
        confirm.write_text(sb.build_bundle(self.src).digest + "\n")
        code, out, _ = self.preview("--save", self.target(), "--confirm-file", str(confirm))
        self.assertEqual(code, 0)
        self.assertIn("# Vilna OS support bundle", out)
        self.assertTrue(os.path.exists(self.target()))

    def test_confirm_file_with_wrong_digest_refused(self) -> None:
        confirm = self.fx.root / "confirm.txt"
        confirm.write_text("0" * 64 + "\n")
        code, _, err = self.preview("--save", self.target(), "--confirm-file", str(confirm))
        self.assertEqual(code, 2)
        self.assertIn("sha256", err)
        self.assertFalse(os.path.exists(self.target()))

    def test_confirm_file_yes_word_is_not_enough(self) -> None:
        confirm = self.fx.root / "confirm.txt"
        confirm.write_text("yes\n")
        code, _, _ = self.preview("--save", self.target(), "--confirm-file", str(confirm))
        self.assertEqual(code, 2)
        self.assertFalse(os.path.exists(self.target()))

    def test_no_preview_with_yes(self) -> None:
        code, out, _ = self.preview("--save", self.target(), "--yes", "--no-preview")
        self.assertEqual(code, 0)
        self.assertEqual(out, "")
        self.assertTrue(os.path.exists(self.target()))

    def test_existing_file_needs_force(self) -> None:
        Path(self.target()).write_text("old")
        code, _, err = self.preview("--save", self.target(), "--yes")
        self.assertEqual(code, 2)
        self.assertIn("--force", err)
        self.assertEqual(Path(self.target()).read_text(), "old")
        code, _, _ = self.preview("--save", self.target(), "--yes", "--force")
        self.assertEqual(code, 0)
        self.assertNotEqual(Path(self.target()).read_text(), "old")

    def test_save_inside_source_refused(self) -> None:
        code, _, err = self.preview("--save", str(self.fx.src / "bundle.md"), "--yes")
        self.assertEqual(code, 2)
        self.assertIn("inside the source", err)

    def test_save_through_dotdot_inside_source_refused(self) -> None:
        (self.fx.root / "other").mkdir()
        path = str(self.fx.root / "other" / ".." / "fixture" / "b.md")
        code, _, _ = self.preview("--save", path, "--yes")
        self.assertEqual(code, 2)

    def test_output_symlink_refused(self) -> None:
        victim = self.fx.root / "victim.txt"
        victim.write_text("keep")
        os.symlink(victim, self.target())
        code, _, _ = self.preview("--save", self.target(), "--yes", "--force")
        self.assertEqual(code, 2)
        self.assertEqual(victim.read_text(), "keep")

    def test_output_fifo_refused(self) -> None:
        os.mkfifo(self.target())
        code, _, _ = self.preview("--save", self.target(), "--yes", "--force")
        self.assertEqual(code, 2)

    def test_output_directory_refused(self) -> None:
        os.mkdir(self.target())
        code, _, _ = self.preview("--save", self.target(), "--yes", "--force")
        self.assertEqual(code, 2)

    def test_output_parent_symlink_refused(self) -> None:
        real = self.fx.root / "real"
        real.mkdir()
        os.symlink(real, self.fx.root / "link")
        code, _, _ = self.preview("--save", str(self.fx.root / "link" / "b.md"), "--yes")
        self.assertEqual(code, 2)
        self.assertEqual(list(real.iterdir()), [])

    def test_confirm_file_symlink_refused(self) -> None:
        confirm = self.fx.root / "confirm.txt"
        real = self.fx.root / "real.txt"
        real.write_text(sb.build_bundle(self.src).digest)
        os.symlink(real, confirm)
        code, _, _ = self.preview("--save", self.target(), "--confirm-file", str(confirm))
        self.assertEqual(code, 2)


class TestHostileInput(Base):
    def test_source_missing(self) -> None:
        code, _, _ = run(["--enable", "--source", str(self.fx.root / "nope")])
        self.assertEqual(code, 2)

    def test_source_is_file(self) -> None:
        code, _, _ = run(["--enable", "--source", str(self.fx.src / "notes.txt")])
        self.assertEqual(code, 2)

    def test_source_symlink(self) -> None:
        link = self.fx.root / "link"
        os.symlink(self.fx.src, link)
        code, _, err = run(["--enable", "--source", str(link)])
        self.assertEqual(code, 2)
        self.assertIn("symbolic link", err)

    def test_real_system_places_refused(self) -> None:
        for place in ("/etc", "/var/log", "/proc", "/root", os.path.expanduser("~")):
            code, out, err = run(["--enable", "--source", place])
            self.assertEqual(code, 2, place)
            self.assertEqual(out, "")
            self.assertIn("never read", err)

    def test_symlink_inside_refused(self) -> None:
        os.symlink("/etc/hostname", self.fx.src / "var/log/link.log")
        code, _, err = self.preview()
        self.assertEqual(code, 2)
        self.assertIn("symbolic link", err)

    def test_symlink_directory_inside_refused(self) -> None:
        os.symlink("/etc", self.fx.src / "logs")
        code, _, _ = self.preview()
        self.assertEqual(code, 2)

    def test_fifo_inside_refused(self) -> None:
        os.mkfifo(self.fx.src / "var/log/fifo.log")
        code, _, err = self.preview()
        self.assertEqual(code, 2)
        self.assertIn("FIFO", err)

    def test_socket_inside_refused(self) -> None:
        sock = socket.socket(socket.AF_UNIX)
        self.addCleanup(sock.close)
        sock.bind(str(self.fx.src / "var/log/sock.log"))
        code, _, err = self.preview()
        self.assertEqual(code, 2)
        self.assertIn("socket", err)

    def test_file_size_limit(self) -> None:
        code, _, err = self.preview("--max-file-bytes", "10")
        self.assertEqual(code, 2)
        self.assertIn("larger than", err)

    def test_line_length_limit(self) -> None:
        (self.fx.src / "var/log/long.log").write_text("x" * (sb.MAX_LINE_CHARS + 1))
        code, _, err = self.preview()
        self.assertEqual(code, 2)
        self.assertIn("line is longer", err)

    def test_depth_limit(self) -> None:
        deep = self.fx.src / "logs"
        for _ in range(sb.MAX_DEPTH + 1):
            deep = deep / "d"
        deep.mkdir(parents=True)
        code, _, err = self.preview()
        self.assertEqual(code, 2)
        self.assertIn("deeper", err)

    def test_file_count_limit(self) -> None:
        with mock.patch.object(sb, "MAX_FILES", 2):
            code, _, err = self.preview()
        self.assertEqual(code, 2)
        self.assertIn("files to collect", err)

    def test_entry_count_limit(self) -> None:
        with mock.patch.object(sb, "MAX_ENTRIES", 2):
            code, _, err = self.preview()
        self.assertEqual(code, 2)
        self.assertIn("entries", err)

    def test_total_size_limit(self) -> None:
        with mock.patch.object(sb, "MAX_TOTAL_BYTES", 10):
            code, _, err = self.preview()
        self.assertEqual(code, 2)
        self.assertIn("together", err)

    def test_invalid_utf8_replaced_with_warning(self) -> None:
        (self.fx.src / "var/log/bad.log").write_bytes(b"ok \xff\xfe end\n")
        code, out, err = self.preview()
        self.assertEqual(code, 0)
        self.assertIn("ok \ufffd\ufffd end", out)
        self.assertIn("invalid UTF-8", err)
        code, _, _ = self.preview("--strict")
        self.assertEqual(code, 1)

    def test_binary_left_out_with_note(self) -> None:
        (self.fx.src / "var/log/bin.log").write_bytes(b"abc\x00def")
        code, out, err = self.preview()
        self.assertEqual(code, 0)
        self.assertIn("[binary file left out", out)
        self.assertNotIn("abcdef", out)
        self.assertIn("binary", err)

    def test_strict_with_skipped_files(self) -> None:
        code, _, _ = self.preview("--strict")
        self.assertEqual(code, 1)

    def test_strict_clean_fixture(self) -> None:
        (self.fx.src / "notes.txt").unlink()
        code, _, _ = self.preview("--strict")
        self.assertEqual(code, 0)

    def test_empty_source(self) -> None:
        empty = self.fx.root / "empty"
        empty.mkdir()
        code, out, _ = run(["--enable", "--source", str(empty)])
        self.assertEqual(code, 0)
        self.assertIn("Collected files: 0", out)


NETWORK_MODULES = frozenset(
    {
        "socket",
        "ssl",
        "urllib",
        "http",
        "smtplib",
        "ftplib",
        "poplib",
        "imaplib",
        "xmlrpc",
        "asyncio",
        "socketserver",
        "webbrowser",
        "telnetlib",
        "subprocess",
        "ctypes",
    }
)


class TestNoNetwork(Base):
    def test_module_imports_no_network_or_process_modules(self) -> None:
        tree = ast.parse(TOOL.read_text())
        names = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                names.update(alias.name.split(".")[0] for alias in node.names)
            elif isinstance(node, ast.ImportFrom) and node.module:
                names.add(node.module.split(".")[0])
        self.assertFalse(names & NETWORK_MODULES, names & NETWORK_MODULES)

    def test_no_dynamic_imports(self) -> None:
        source = TOOL.read_text()
        self.assertNotIn("__import__", source)
        self.assertNotIn("importlib", source)

    def test_run_loads_no_network_module(self) -> None:
        script = (
            "import sys; sys.dont_write_bytecode = True; sys.path.insert(0, sys.argv[1]); "
            "import support_bundle as sb; code = sb.main(['--enable', '--source', sys.argv[2]]); "
            "bad = sorted(m for m in sys.modules if m.split('.')[0] in "
            + repr(sorted(NETWORK_MODULES))
            + "); print(code, bad)"
        )
        result = subprocess.run(
            [sys.executable, "-c", script, str(HERE), self.src],
            capture_output=True,
            text=True,
            check=False,
            timeout=60,
        )
        self.assertEqual(result.stdout.strip().splitlines()[-1], "0 []", result.stderr)

    def test_no_network_calls(self) -> None:
        def boom(*_a: object, **_k: object) -> None:
            raise AssertionError("network call attempted")

        with (
            mock.patch.object(socket, "socket", boom),
            mock.patch.object(socket, "create_connection", boom),
            mock.patch.object(socket, "getaddrinfo", boom),
        ):
            code, _, _ = self.preview("--save", str(self.fx.root / "b.md"), "--yes")
        self.assertEqual(code, 0)


if __name__ == "__main__":
    unittest.main()
