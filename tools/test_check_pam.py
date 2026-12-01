#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Tests for tools/check_pam.py (PAM configs and the scripts that change them).

Every test writes small files into a temporary folder and checks them the way
``main()`` does; there is a test for every rule and one for the good files.

Run: python3 tools/test_check_pam.py
"""

from __future__ import annotations

import contextlib
import io
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.dont_write_bytecode = True
ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))

import check_pam as cp  # noqa: E402  (after sys.path.insert above)

HEADER = "#%PAM-1.0\n"


def pam(*lines: str, header: bool = True) -> str:
    body = "\n".join(lines) + "\n"
    return (HEADER if header else "") + body


GOOD_UNIX = pam(
    "auth     required  pam_unix.so",
    "account  required  pam_unix.so",
    "password required  pam_unix.so try_first_pass",
    "session  required  pam_unix.so",
)
GOOD_FPRINTD = pam(
    "auth     sufficient pam_fprintd.so",
    "auth     required   pam_unix.so try_first_pass",
    "account  required   pam_unix.so",
    "password required   pam_unix.so",
    "session  required   pam_unix.so",
)
GOOD_SU = pam(
    "auth     sufficient pam_rootok.so",
    "auth     required   pam_unix.so",
    "account  required   pam_unix.so",
    "password required   pam_unix.so",
    "session  required   pam_unix.so",
)


class Repo(unittest.TestCase):
    """A folder of files to check; ``complete`` uses the same path filters as main()."""

    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.addCleanup(mock.patch.object(cp, "LEGACY", frozenset()).start)
        self.addCleanup(mock.patch.object(cp, "DOCUMENTED_NULLOK", frozenset()).start)

    def write(self, path: str, text: str | bytes) -> str:
        target = self.root / path
        target.parent.mkdir(parents=True, exist_ok=True)
        if isinstance(text, bytes):
            target.write_bytes(text)
        else:
            target.write_text(text, encoding="utf-8")
        return path

    def problems(
        self, *paths: str, complete: bool = False, all_paths: list[str] | None = None
    ) -> list[cp.Problem]:
        listed = all_paths if all_paths is not None else list(paths)
        return cp.check(self.root, listed, complete=complete)[0]

    def errors(self, *paths: str, complete: bool = False, rule: str | None = None) -> list[str]:
        found = [item for item in self.problems(*paths, complete=complete) if not item.warning]
        if rule is not None:
            found = [item for item in found if item.rule == rule]
        return [str(item) for item in found]

    def warnings(self, *paths: str, complete: bool = False) -> list[str]:
        return [str(item) for item in self.problems(*paths, complete=complete) if item.warning]

    def run_main(self, args: list[str] | None = None) -> tuple[int, str, str]:
        stdout, stderr = io.StringIO(), io.StringIO()
        with (
            mock.patch.object(cp, "ROOT", self.root),
            contextlib.redirect_stdout(stdout),
            contextlib.redirect_stderr(stderr),
        ):
            if args:
                cwd = os.getcwd()
                os.chdir(self.root)
                try:
                    code = cp.main(args)
                finally:
                    os.chdir(cwd)
            else:
                code = cp.main([])
        return code, stdout.getvalue(), stderr.getvalue()


class GoodConfigs(Repo):
    def test_unix_common_auth(self) -> None:
        path = self.write("image/pam.d/common-auth", GOOD_UNIX)
        self.assertEqual(self.errors(path), [])

    def test_fprintd_only_in_gdm_fingerprint(self) -> None:
        path = self.write("image/pam.d/gdm-fingerprint", GOOD_FPRINTD)
        self.assertEqual(self.errors(path), [])

    def test_rootok_in_su(self) -> None:
        path = self.write("image/pam.d/su", GOOD_SU)
        self.assertEqual(self.errors(path), [])

    def test_rootok_in_su_l(self) -> None:
        path = self.write("image/pam.d/su-l", GOOD_SU)
        self.assertEqual(self.errors(path), [])

    def test_permit_in_account_and_session_is_allowed(self) -> None:
        path = self.write(
            "image/pam.d/other",
            pam(
                "auth     required  pam_unix.so",
                "account  required  pam_permit.so",
                "password required  pam_unix.so",
                "session  optional  pam_permit.so",
            ),
        )
        self.assertEqual(self.errors(path), [])

    def test_commented_fprintd_in_sudo_is_ignored(self) -> None:
        path = self.write(
            "image/pam.d/sudo",
            pam(
                "# auth sufficient pam_fprintd.so",
                "auth     required  pam_unix.so",
                "account  required  pam_unix.so",
                "password required  pam_unix.so",
                "session  required  pam_unix.so",
            ),
        )
        self.assertEqual(self.errors(path), [])

    def test_requires_pam_config_is_not_a_call(self) -> None:
        path = self.write(
            "obs/packages/patterns-vilna/patterns-vilna.spec",
            "Name: patterns-vilna\nRequires:       pam-config\nRequires:       fprintd-pam\n",
        )
        self.assertEqual(self.errors(path), [])

    def test_pam_config_delete_fprint_is_allowed(self) -> None:
        path = self.write(
            "obs/images/Vilna/config.sh",
            "#!/bin/sh\npam-config --delete --fprint\n",
        )
        self.assertEqual(self.errors(path), [])

    def test_echo_of_pam_config_is_not_a_call(self) -> None:
        path = self.write(
            "obs/images/Vilna/config.sh",
            "#!/bin/sh\n"
            'echo "do not run: pam-config --add --fprint"\n'
            "echo pam-config --add --fprint\n",
        )
        self.assertEqual(self.errors(path), [])

    def test_nullok_secure_is_not_nullok(self) -> None:
        path = self.write(
            "image/pam.d/login",
            pam("auth required pam_unix.so nullok_secure try_first_pass"),
        )
        self.assertEqual(self.errors(path, rule="nullok"), [])

    def test_include_is_not_a_module(self) -> None:
        path = self.write(
            "image/pam.d/sudo",
            pam(
                "auth     include   common-auth",
                "account  include   common-account",
                "password include   common-password",
                "session  include   common-session",
            ),
        )
        self.assertEqual(self.errors(path), [])

    def test_substack_is_not_a_module(self) -> None:
        path = self.write(
            "image/pam.d/login",
            pam("auth substack common-auth", "account include common-account"),
        )
        self.assertEqual(self.errors(path), [])

    def test_optional_missing_module_dash_prefix(self) -> None:
        path = self.write(
            "image/pam.d/gdm-fingerprint",
            pam("-auth sufficient pam_fprintd.so", "auth required pam_unix.so"),
        )
        self.assertEqual(self.errors(path), [])

    def test_bracket_control(self) -> None:
        path = self.write(
            "image/pam.d/common-auth",
            pam(
                "auth [success=1 default=ignore] pam_unix.so try_first_pass",
                "auth required pam_deny.so",
            ),
        )
        self.assertEqual(self.errors(path), [])

    def test_module_path_in_gdm_fingerprint(self) -> None:
        path = self.write(
            "image/pam.d/gdm-fingerprint",
            pam("auth sufficient /usr/lib64/security/pam_fprintd.so"),
        )
        self.assertEqual(self.errors(path), [])

    def test_pam_conf_four_field_form_allowed(self) -> None:
        path = self.write(
            "image/etc/pam.conf",
            "gdm-fingerprint auth sufficient pam_fprintd.so\n"
            "gdm-fingerprint auth required pam_unix.so\n",
        )
        self.assertEqual(self.errors(path), [])


class FprintdForbidden(Repo):
    def _assert_forbidden(self, service: str) -> None:
        path = self.write(
            f"image/pam.d/{service}",
            pam("auth sufficient pam_fprintd.so", "auth required pam_unix.so"),
        )
        messages = self.errors(path, rule="fprintd")
        self.assertTrue(messages, f"expected a fprintd error in {service}")
        self.assertTrue(any(service in item and "gdm-fingerprint" in item for item in messages))

    def test_common_auth(self) -> None:
        self._assert_forbidden("common-auth")

    def test_sudo(self) -> None:
        self._assert_forbidden("sudo")

    def test_polkit_1(self) -> None:
        self._assert_forbidden("polkit-1")

    def test_su(self) -> None:
        self._assert_forbidden("su")

    def test_login(self) -> None:
        self._assert_forbidden("login")

    def test_named_forbidden_set(self) -> None:
        self.assertEqual(
            set(cp.FPRINTD_NAMED_FORBIDDEN),
            {"common-auth", "sudo", "polkit-1", "su", "login"},
        )

    def test_other_service_sshd(self) -> None:
        self._assert_forbidden("sshd")

    def test_other_service_gdm_password(self) -> None:
        self._assert_forbidden("gdm-password")

    def test_without_so_suffix(self) -> None:
        path = self.write("image/pam.d/sudo", pam("auth sufficient pam_fprintd"))
        self.assertTrue(self.errors(path, rule="fprintd"))

    def test_usr_lib_pam_d_path(self) -> None:
        path = self.write(
            "obs/packages/foo/usr/lib/pam.d/login",
            pam("auth sufficient pam_fprintd.so"),
        )
        self.assertTrue(self.errors(path, rule="fprintd"))

    def test_pam_config_add_fprint(self) -> None:
        path = self.write("obs/images/Vilna/config.sh", "#!/bin/sh\npam-config --add --fprint\n")
        messages = self.errors(path, rule="fprintd")
        self.assertTrue(any("common-auth" in item for item in messages))

    def test_pam_config_short_add_fprintd(self) -> None:
        path = self.write("obs/images/Vilna/config.sh", "#!/bin/sh\npam-config -a --fprintd\n")
        self.assertTrue(self.errors(path, rule="fprintd"))

    def test_pam_config_continuation(self) -> None:
        path = self.write(
            "obs/images/Vilna/config.sh",
            "#!/bin/sh\npam-config \\\n  --add \\\n  --fprint\n",
        )
        self.assertTrue(self.errors(path, rule="fprintd"))

    def test_pam_config_absolute_path(self) -> None:
        path = self.write(
            "obs/packages/foo/foo.spec",
            "%post\n/usr/sbin/pam-config --add --fprint\n",
        )
        self.assertTrue(self.errors(path, rule="fprintd"))

    def test_sudo_pam_config(self) -> None:
        path = self.write(
            "installer/tools/setup.sh",
            "#!/bin/sh\nsudo pam-config --add --fprint\n",
        )
        self.assertTrue(self.errors(path, rule="fprintd"))

    def test_heredoc_to_sudo(self) -> None:
        path = self.write(
            "obs/images/Vilna/config.sh",
            "#!/bin/sh\ncat >/etc/pam.d/sudo <<'EOF'\n"
            "%# not a pam header\n"
            "auth sufficient pam_fprintd.so\nauth required pam_unix.so\nEOF\n",
        )
        messages = self.errors(path, rule="fprintd")
        self.assertTrue(any("sudo" in item for item in messages))

    def test_echo_append_to_common_auth(self) -> None:
        path = self.write(
            "obs/images/Vilna/config.sh",
            '#!/bin/sh\necho "auth sufficient pam_fprintd.so" >> /etc/pam.d/common-auth\n',
        )
        # echo of a PAM line that is also written to pam.d is a change, not a
        # mere print of a pam-config command.
        messages = self.errors(path, rule="fprintd")
        self.assertTrue(any("common-auth" in item for item in messages))

    def test_printf_to_usr_lib_login(self) -> None:
        path = self.write(
            "obs/images/Vilna/config.sh",
            "#!/bin/sh\nprintf 'auth sufficient pam_fprintd.so\\n' > /usr/lib/pam.d/login\n",
        )
        self.assertTrue(self.errors(path, rule="fprintd"))

    def test_unknown_service_in_script(self) -> None:
        path = self.write(
            "obs/images/Vilna/config.sh",
            '#!/bin/sh\nprintf "auth sufficient pam_fprintd.so\\n" > /tmp/auth\n',
        )
        messages = self.errors(path, rule="fprintd")
        self.assertTrue(any("unknown service" in item for item in messages))


class Nullok(Repo):
    def test_auth_nullok(self) -> None:
        path = self.write("image/pam.d/common-auth", pam("auth required pam_unix.so nullok"))
        messages = self.errors(path, rule="nullok")
        self.assertTrue(messages)
        self.assertTrue(any("not documented" in item for item in messages))

    def test_password_nullok_among_options(self) -> None:
        path = self.write(
            "image/pam.d/common-password",
            pam("password required pam_unix.so sha512 nullok try_first_pass"),
        )
        self.assertTrue(self.errors(path, rule="nullok"))

    def test_documented_nullok_is_allowed(self) -> None:
        path = self.write("image/pam.d/rescue", pam("auth required pam_unix.so nullok"))
        with mock.patch.object(cp, "DOCUMENTED_NULLOK", frozenset({(path, "rescue")})):
            self.assertEqual(self.errors(path, rule="nullok"), [])

    def test_documented_nullok_does_not_cover_another_service(self) -> None:
        path = self.write("image/pam.d/login", pam("auth required pam_unix.so nullok"))
        with mock.patch.object(cp, "DOCUMENTED_NULLOK", frozenset({(path, "rescue")})):
            self.assertTrue(self.errors(path, rule="nullok"))

    def test_pam_config_unix_nullok(self) -> None:
        path = self.write(
            "obs/images/Vilna/config.sh",
            "#!/bin/sh\npam-config --add --unix --unix-nullok\n",
        )
        self.assertTrue(self.errors(path, rule="nullok"))

    def test_nullok_in_comment_is_ignored(self) -> None:
        path = self.write(
            "image/pam.d/common-auth",
            pam("auth required pam_unix.so  # nullok was removed on purpose"),
        )
        self.assertEqual(self.errors(path, rule="nullok"), [])

    def test_nullok_on_session_is_not_a_password_rule(self) -> None:
        path = self.write(
            "image/pam.d/common-session",
            pam("session required pam_unix.so nullok"),
        )
        self.assertEqual(self.errors(path, rule="nullok"), [])


class Rootok(Repo):
    def test_in_sudo(self) -> None:
        path = self.write("image/pam.d/sudo", pam("auth sufficient pam_rootok.so"))
        messages = self.errors(path, rule="rootok")
        self.assertTrue(any("not in sudo" in item for item in messages))

    def test_in_login(self) -> None:
        path = self.write("image/pam.d/login", pam("auth sufficient pam_rootok.so"))
        self.assertTrue(self.errors(path, rule="rootok"))

    def test_in_common_auth(self) -> None:
        path = self.write("image/pam.d/common-auth", pam("auth sufficient pam_rootok.so"))
        self.assertTrue(self.errors(path, rule="rootok"))

    def test_in_polkit_1(self) -> None:
        path = self.write("image/pam.d/polkit-1", pam("auth sufficient pam_rootok.so"))
        self.assertTrue(self.errors(path, rule="rootok"))

    def test_unknown_service(self) -> None:
        path = self.write(
            "obs/images/Vilna/config.sh",
            '#!/bin/sh\necho "auth sufficient pam_rootok.so" > /tmp/x\n',
        )
        self.assertTrue(any("unknown service" in item for item in self.errors(path, rule="rootok")))


class Permit(Repo):
    def test_auth_required_permit(self) -> None:
        path = self.write("image/pam.d/login", pam("auth required pam_permit.so"))
        messages = self.errors(path, rule="permit")
        self.assertTrue(any("not allowed in auth" in item for item in messages))

    def test_auth_bracket_permit(self) -> None:
        path = self.write(
            "image/pam.d/sshd",
            pam("auth [success=1 default=ignore] pam_permit.so"),
        )
        self.assertTrue(self.errors(path, rule="permit"))

    def test_password_permit_is_allowed(self) -> None:
        path = self.write("image/pam.d/other", pam("password optional pam_permit.so"))
        self.assertEqual(self.errors(path, rule="permit"), [])


class Discovery(Repo):
    def test_complete_ignores_pam_outside_scan_roots(self) -> None:
        path = self.write("docs/pam.d/sudo", pam("auth sufficient pam_fprintd.so"))
        found = self.problems(path, complete=True, all_paths=[path, "README.md"])
        self.assertEqual(found, [])

    def test_argument_checks_file_outside_scan_roots(self) -> None:
        path = self.write("docs/pam.d/sudo", pam("auth sufficient pam_fprintd.so"))
        self.assertTrue(self.errors(path, complete=False, rule="fprintd"))

    def test_spec_anywhere_with_pam_config_is_checked(self) -> None:
        path = self.write("thirdparty/foo.spec", "%post\npam-config --add --fprint\n")
        self.assertTrue(self.errors(path, complete=True, rule="fprintd"))

    def test_shell_anywhere_with_pam_config_is_checked(self) -> None:
        path = self.write("tools/setup.sh", "#!/bin/sh\npam-config --add --fprint\n")
        self.assertTrue(self.errors(path, complete=True, rule="fprintd"))

    def test_complete_skips_markdown_under_image(self) -> None:
        path = self.write(
            "image/docs/notes.md",
            "Do not put pam_fprintd.so in common-auth.\n",
        )
        self.assertEqual(self.problems(path, complete=True), [])

    def test_service_from_basename_without_pam_d(self) -> None:
        path = self.write("image/configs/common-auth", pam("auth sufficient pam_fprintd.so"))
        messages = self.errors(path, rule="fprintd")
        self.assertTrue(any("common-auth" in item for item in messages))

    def test_dot_pam_suffix(self) -> None:
        path = self.write("installer/data/sudo.pam", pam("auth sufficient pam_fprintd.so"))
        self.assertTrue(any("sudo" in item for item in self.errors(path, rule="fprintd")))

    def test_unrelated_installer_python_is_skipped(self) -> None:
        path = self.write(
            "installer/src/vilna_installer/wizard.py", "def main() -> None:\n    return\n"
        )
        stats = cp.check(self.root, [path], complete=True)[1]
        self.assertEqual(stats["scanned"], 0)

    def test_pam_config_add_unix_without_nullok_is_clean(self) -> None:
        path = self.write("obs/images/Vilna/config.sh", "#!/bin/sh\npam-config --add --unix\n")
        self.assertEqual(self.errors(path), [])


class Robustness(Repo):
    def test_binary_is_skipped(self) -> None:
        path = self.write("image/pam.d/sudo", b"auth required pam_unix.so\0\xff")
        self.assertEqual(self.problems(path), [])

    def test_symlink_is_skipped(self) -> None:
        target = self.write("image/pam.d/real", pam("auth sufficient pam_fprintd.so"))
        link = "image/pam.d/sudo"
        (self.root / link).parent.mkdir(parents=True, exist_ok=True)
        os.symlink(self.root / target, self.root / link)
        self.assertEqual(self.problems(link), [])

    def test_unreadable_is_an_error(self) -> None:
        path = self.write("image/pam.d/sudo", GOOD_UNIX)
        err = OSError(13, "Permission denied")
        with mock.patch.object(Path, "read_bytes", side_effect=err):
            messages = self.errors(path, rule="unreadable")
        self.assertTrue(messages)
        self.assertTrue(any("cannot read" in item for item in messages))

    def test_too_large_is_a_warning(self) -> None:
        path = self.write("image/pam.d/sudo", GOOD_UNIX)
        with mock.patch.object(cp, "MAX_BYTES", 1):
            warnings = self.warnings(path)
        self.assertTrue(any("not scanned" in item for item in warnings))
        self.assertEqual(self.errors(path), [])  # without the patch, the file is fine

    def test_utf16_is_read(self) -> None:
        path = self.write(
            "image/pam.d/sudo",
            "auth sufficient pam_fprintd.so\n".encode("utf-16"),
        )
        self.assertTrue(self.errors(path, rule="fprintd"))

    def test_invalid_utf8_is_replaced_and_still_parsed(self) -> None:
        path = self.write(
            "image/pam.d/login",
            b"auth required pam_unix.so\n# \xff\nauth required pam_permit.so\n",
        )
        self.assertTrue(self.errors(path, rule="permit"))

    def test_empty_file(self) -> None:
        path = self.write("image/pam.d/common-auth", "")
        self.assertEqual(self.problems(path), [])

    def test_comments_only(self) -> None:
        path = self.write("image/pam.d/common-auth", "#%PAM-1.0\n# nothing else\n")
        self.assertEqual(self.problems(path), [])


class Legacy(Repo):
    def test_known_finding_becomes_a_warning(self) -> None:
        path = self.write("image/pam.d/sudo", pam("auth sufficient pam_fprintd.so"))
        with mock.patch.object(cp, "LEGACY", frozenset({(path, "fprintd", "sudo")})):
            found = self.problems(path, complete=True)
        self.assertTrue(found)
        self.assertTrue(all(item.warning and item.legacy for item in found))
        self.assertTrue(any("LEGACY:" in str(item) for item in found))
        self.assertFalse(any(not item.warning for item in found))

    def test_stale_legacy_is_a_warning(self) -> None:
        path = self.write("image/pam.d/sudo", GOOD_UNIX)
        with mock.patch.object(cp, "LEGACY", frozenset({(path, "fprintd", "sudo")})):
            found = self.problems(path, complete=True)
        self.assertTrue(any(item.warning and "matches nothing" in item.message for item in found))

    def test_stale_legacy_not_reported_for_a_single_file(self) -> None:
        path = self.write("image/pam.d/sudo", GOOD_UNIX)
        other = "image/pam.d/login"
        with mock.patch.object(cp, "LEGACY", frozenset({(other, "permit", "login")})):
            found = self.problems(path, complete=False)
        self.assertEqual(found, [])

    def test_legacy_does_not_hide_a_different_rule(self) -> None:
        path = self.write(
            "image/pam.d/sudo",
            pam("auth sufficient pam_fprintd.so", "auth required pam_permit.so"),
        )
        with mock.patch.object(cp, "LEGACY", frozenset({(path, "fprintd", "sudo")})):
            found = self.problems(path, complete=True)
        self.assertTrue(any(item.rule == "fprintd" and item.warning for item in found))
        self.assertTrue(any(item.rule == "permit" and not item.warning for item in found))


class Main(Repo):
    def test_help(self) -> None:
        code, out, err = self.run_main(["--help"])
        self.assertEqual(code, 0)
        self.assertIn("usage:", out)
        self.assertEqual(err, "")

    def test_short_help(self) -> None:
        code, out, _err = self.run_main(["-h"])
        self.assertEqual(code, 0)
        self.assertIn("usage:", out)

    def test_unknown_flag(self) -> None:
        code, _out, err = self.run_main(["--nope"])
        self.assertEqual(code, 2)
        self.assertIn("usage:", err)

    def test_missing_file(self) -> None:
        code, _out, err = self.run_main(["image/pam.d/missing"])
        self.assertEqual(code, 2)
        self.assertIn("no such file", err)

    def test_good_file_argument(self) -> None:
        path = self.write("image/pam.d/gdm-fingerprint", GOOD_FPRINTD)
        code, out, err = self.run_main([path])
        self.assertEqual(code, 0, err)
        self.assertIn("0 errors", out)

    def test_bad_file_argument(self) -> None:
        path = self.write("image/pam.d/sudo", pam("auth sufficient pam_fprintd.so"))
        code, _out, err = self.run_main([path])
        self.assertEqual(code, 1)
        self.assertIn("pam_fprintd", err)
        self.assertIn(path, err)

    def test_git_ls_files_failure(self) -> None:
        with mock.patch.object(cp, "tracked_files", side_effect=OSError("no git")):
            code, _out, err = self.run_main(None)
        # run_main([]) patches ROOT and calls main([]); tracked_files is used.
        self.assertEqual(code, 2)
        self.assertIn("git ls-files", err)

    def test_no_args_on_empty_tree(self) -> None:
        def no_files(_root: Path) -> list[str]:
            return []

        with mock.patch.object(cp, "tracked_files", no_files):
            code, out, err = self.run_main(None)
        self.assertEqual(code, 0, err)
        self.assertIn("0 errors", out)
        self.assertIn("0 warnings", out)


class RealRepo(unittest.TestCase):
    def test_main_on_current_repo(self) -> None:
        stdout, stderr = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
            code = cp.main([])
        self.assertEqual(code, 0, stderr.getvalue())
        self.assertIn("0 errors", stdout.getvalue())
        self.assertEqual(stderr.getvalue(), "")

    def test_parse_helpers(self) -> None:
        self.assertIsNone(cp.parse_pam_line("# auth required pam_unix.so"))
        self.assertIsNone(cp.parse_pam_line(""))
        self.assertIsNone(cp.parse_pam_line("auth required"))
        line = cp.parse_pam_line("auth required pam_unix.so nullok")
        assert line is not None
        self.assertEqual(line.ptype, "auth")
        self.assertEqual(line.module, "pam_unix")
        self.assertEqual(line.options, ("nullok",))
        included = cp.parse_pam_line("auth include common-auth")
        assert included is not None
        self.assertTrue(included.include)

    def test_problem_str_format(self) -> None:
        item = cp.Problem("a/b", "msg", line=3, warning=True, rule="x", service="su", legacy=True)
        self.assertEqual(str(item), "a/b: warning: LEGACY: line 3: msg")


class ParseEdges(Repo):
    def test_case_insensitive_type(self) -> None:
        path = self.write("image/pam.d/login", "Auth required pam_permit.so\n")
        self.assertTrue(self.errors(path, rule="permit"))

    def test_and_then_also_unix(self) -> None:
        path = self.write(
            "obs/images/Vilna/config.sh",
            "#!/bin/sh\npam-config --add --fprint && pam-config --add --unix\n",
        )
        self.assertTrue(self.errors(path, rule="fprintd"))
        self.assertEqual(self.errors(path, rule="nullok"), [])

    def test_tee_heredoc(self) -> None:
        path = self.write(
            "obs/images/Vilna/config.sh",
            "#!/bin/sh\ntee /etc/pam.d/polkit-1 <<END\nauth sufficient pam_fprintd.so\nEND\n",
        )
        self.assertTrue(any("polkit-1" in item for item in self.errors(path, rule="fprintd")))

    def test_multiple_findings_in_one_file(self) -> None:
        path = self.write(
            "image/pam.d/login",
            pam(
                "auth sufficient pam_fprintd.so",
                "auth required   pam_unix.so nullok",
                "auth required   pam_permit.so",
                "auth sufficient pam_rootok.so",
            ),
        )
        found = [item.rule for item in self.problems(path) if not item.warning]
        self.assertEqual(sorted(found), ["fprintd", "nullok", "permit", "rootok"])

    def test_hash_in_option_is_not_a_comment(self) -> None:
        # A # that is not preceded by space starts a comment in PAM; options
        # do not contain '#'. A trailing comment after a space is stripped.
        path = self.write(
            "image/pam.d/common-auth",
            pam("auth required pam_unix.so try_first_pass # keep"),
        )
        self.assertEqual(self.errors(path), [])


if __name__ == "__main__":
    unittest.main()
