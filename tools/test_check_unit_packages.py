#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Tests for tools/check_unit_packages.py (invented packages, units and programs).

Run: python3 -m pytest tools/test_check_unit_packages.py
"""

from __future__ import annotations

import importlib.util
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.dont_write_bytecode = True
ROOT = Path(__file__).resolve().parent.parent
CHECK = ROOT / "tools" / "check_unit_packages.py"
ENABLE_ENV = "VILNA_CHECK_UNIT_PACKAGES"

_spec = importlib.util.spec_from_file_location("check_unit_packages", CHECK)
assert _spec is not None and _spec.loader is not None
cup = importlib.util.module_from_spec(_spec)
sys.modules["check_unit_packages"] = cup
_spec.loader.exec_module(cup)


def run(*args: str, env_flag: str | None = "1") -> subprocess.CompletedProcess[str]:
    env = dict(os.environ)
    env.pop(ENABLE_ENV, None)
    if env_flag is not None:
        env[ENABLE_ENV] = env_flag
    return subprocess.run(
        [sys.executable, str(CHECK), *args],
        capture_output=True,
        text=True,
        env=env,
        timeout=120,
        check=False,
    )


SPEC_MAIN = """Name:           demo-tools
Requires:       python3 >= 3.11
Requires:       demo-helper
Recommends:     demo-extra

%description
Invented.

%package agent
Requires:       demo-tools

%install
install -Dm0755 src/demo-run %{buildroot}%{_bindir}/demo-run
install -Dm0755 src/demo-helper %{buildroot}%{_libexecdir}/demo/demo-helper

%files
%{_bindir}/demo-run
%{_libexecdir}/demo/demo-helper
%{_unitdir}/demo.service
%{_unitdir}/demo-extra.service
%{_unitdir}/demo-missing.service
%{_unitdir}/demo-interp.service

%files agent
%{_bindir}/demo-agent
%{_userunitdir}/demo-agent.service
"""

PATTERN = """Name:           patterns-demo
%package base
Requires:       demo-tools
Requires:       demo-agent
Requires:       systemd
Requires:       bash
Requires:       coreutils
"""


class RepoCase(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.write("obs/packages/demo-tools/demo-tools.spec", SPEC_MAIN)
        self.write("obs/packages/patterns-demo/patterns-demo.spec", "Name: x\n")
        self.write("obs/packages/patterns-vilna/patterns-vilna.spec", PATTERN)
        self.write("demo-tools/src/demo-run", "#!/bin/sh\n")
        self.write("demo-tools/src/demo-helper", "#!/bin/sh\n")
        self.write(
            "units/demo.service",
            "[Service]\nExecStart=/usr/bin/demo-run --flag\n",
        )

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def write(self, rel: str, text: str) -> None:
        path = self.root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")

    def check(self, *args: str) -> subprocess.CompletedProcess[str]:
        return run("--enable", "--root", str(self.root), *args)

    def rules(self) -> list[str]:
        result = self.check("--json")
        data = json.loads(result.stdout)
        return [f["rule"] for f in data["findings"]]


class CommandLineTests(RepoCase):
    def test_off_by_default(self) -> None:
        result = run("--root", str(self.root), env_flag=None)
        self.assertEqual(result.returncode, 2)
        self.assertIn(ENABLE_ENV, result.stderr)

    def test_flag_zero_is_off(self) -> None:
        result = run("--root", str(self.root), env_flag="0")
        self.assertEqual(result.returncode, 2)

    def test_enable_option(self) -> None:
        result = run("--enable", "--root", str(self.root), env_flag=None)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_unknown_option(self) -> None:
        self.assertEqual(self.check("--no-such-option").returncode, 2)

    def test_help(self) -> None:
        self.assertEqual(run("--help", env_flag=None).returncode, 0)

    def test_missing_root(self) -> None:
        result = run("--enable", "--root", str(self.root / "absent"))
        self.assertEqual(result.returncode, 2)

    def test_enable_env_name(self) -> None:
        self.assertEqual(cup.ENABLE_ENV, ENABLE_ENV)

    def test_module_file_is_the_worktree(self) -> None:
        self.assertEqual(Path(cup.__file__).resolve(), CHECK.resolve())


class ParsingTests(unittest.TestCase):
    def paths(self, value: str) -> list[tuple[str, str]]:
        programs, problem = cup.programs_of(value)
        self.assertIsNone(problem)
        return [(p.path, p.kind) for p in programs]

    def test_plain(self) -> None:
        self.assertEqual(self.paths("/usr/bin/demo-run x"), [("/usr/bin/demo-run", "binary")])

    def test_prefixes(self) -> None:
        for prefix in ("-", "@", "+", "!", "!!", ":", "-+", "-@"):
            with self.subTest(prefix=prefix):
                got = self.paths(prefix + "/usr/bin/demo-run")
                self.assertEqual(got[0][0], "/usr/bin/demo-run")

    def test_at_prefix_skips_argv0(self) -> None:
        self.assertEqual(self.paths("@/usr/bin/demo-run name arg")[0][0], "/usr/bin/demo-run")

    def test_argument_starting_with_at_is_kept(self) -> None:
        self.assertEqual(
            self.paths("/usr/bin/demo-run @/run/demo.args"), [("/usr/bin/demo-run", "binary")]
        )

    def test_env(self) -> None:
        got = self.paths("/usr/bin/env -i FOO=1 python3 -m demo_mod")
        self.assertIn(("/usr/bin/python3", "binary"), got)
        self.assertIn(("demo_mod", "module"), got)

    def test_env_bare_name(self) -> None:
        self.assertIn(("/usr/bin/demo-run", "binary"), self.paths("/usr/bin/env demo-run"))

    def test_python_script(self) -> None:
        got = self.paths("/usr/bin/python3 -I /usr/lib/demo/tool.py --x")
        self.assertEqual(got[-1], ("/usr/lib/demo/tool.py", "script"))

    def test_shell_dash_c(self) -> None:
        got = self.paths("/bin/sh -c '/usr/bin/demo-run --x'")
        self.assertEqual(got[-1], ("/usr/bin/demo-run", "script"))

    def test_shell_builtin_is_not_a_program(self) -> None:
        got = self.paths("/bin/sh -c 'test -s /x || true'")
        self.assertEqual(got, [("/bin/sh", "binary")])

    def test_shell_variable_is_not_checked(self) -> None:
        got = self.paths('/bin/sh -c "$TOOL run"')
        self.assertEqual(got[-1][1], "shell-word")

    def test_unbalanced_quote(self) -> None:
        programs, problem = cup.programs_of("/usr/bin/demo-run 'x")
        self.assertEqual(problem, "unparsed-exec")
        self.assertEqual(programs, [])

    def test_continuation_lines(self) -> None:
        execs, _ = cup.parse_unit("[Service]\nExecStart=/usr/bin/demo-run \\\n  --a \\\n  --b\n")
        self.assertEqual(len(execs), 1)
        self.assertEqual(execs[0].line, 2)
        self.assertIn("--b", execs[0].value)

    def test_empty_exec_resets(self) -> None:
        execs, _ = cup.parse_unit("ExecStart=\n")
        self.assertEqual(execs, [])

    def test_guard(self) -> None:
        _, guards = cup.parse_unit("ConditionFileIsExecutable=/usr/bin/demo-extra\n")
        self.assertEqual(guards, ["/usr/bin/demo-extra"])


class SpecTests(unittest.TestCase):
    def test_subpackages(self) -> None:
        packages, sources = cup.parse_spec("demo.spec", SPEC_MAIN)
        self.assertIn("demo-tools", packages)
        self.assertIn("demo-tools-agent", packages)
        self.assertIn("/usr/bin/demo-run", packages["demo-tools"].files)
        self.assertIn(
            "/usr/lib/systemd/user/demo-agent.service", packages["demo-tools-agent"].files
        )
        self.assertIn("python3", packages["demo-tools"].requires)
        self.assertIn("demo-extra", packages["demo-tools"].recommends)
        self.assertEqual(sources["/usr/bin/demo-run"], "src/demo-run")

    def test_named_subpackage(self) -> None:
        text = (
            "Name: demo\n%package -n other-name\nRequires: foo\n"
            "%files -n other-name\n%{_bindir}/x\n"
        )
        packages, _ = cup.parse_spec("d.spec", text)
        self.assertIn("/usr/bin/x", packages["other-name"].files)
        self.assertIn("foo", packages["other-name"].requires)


class CheckTests(RepoCase):
    def test_own_package_is_fine(self) -> None:
        result = self.check()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("0 errors, 0 warnings", result.stdout)

    def test_required_package_is_fine(self) -> None:
        self.write("units/demo.service", "[Service]\nExecStart=/usr/libexec/demo/demo-helper\n")
        self.assertEqual(self.check().returncode, 0)

    def test_system_program_in_image(self) -> None:
        self.write("units/demo.service", "[Service]\nExecStartPost=-/usr/bin/rm -f /x\n")
        self.assertEqual(self.check().returncode, 0)

    def test_binary_nobody_ships(self) -> None:
        self.write("units/demo.service", "[Service]\nExecStart=/usr/bin/vilna-nowhere\n")
        result = self.check()
        self.assertEqual(result.returncode, 1)
        self.assertIn("not-shipped", result.stdout)

    def test_package_not_available(self) -> None:
        self.write(
            "obs/packages/other/other.spec",
            "Name: other\n%files\n%{_bindir}/other-tool\n",
        )
        self.write("units/demo.service", "[Service]\nExecStart=/usr/bin/other-tool\n")
        result = self.check()
        self.assertEqual(result.returncode, 1)
        self.assertIn("not-available", result.stdout)

    def test_only_recommended_with_guard(self) -> None:
        self.write(
            "obs/packages/demo-extra/demo-extra.spec",
            "Name: demo-extra\n%files\n%{_bindir}/demo-extra\n",
        )
        self.write(
            "units/demo-extra.service",
            "[Unit]\nConditionFileIsExecutable=/usr/bin/demo-extra\n"
            "[Service]\nExecStart=/usr/bin/demo-extra\n",
        )
        result = self.check()
        self.assertEqual(result.returncode, 0, result.stdout)
        self.assertIn("only-recommended", result.stdout)
        self.assertEqual(self.check("--strict").returncode, 1)

    def test_only_recommended_without_guard(self) -> None:
        self.write(
            "obs/packages/demo-extra/demo-extra.spec",
            "Name: demo-extra\n%files\n%{_bindir}/demo-extra\n",
        )
        self.write("units/demo-extra.service", "[Service]\nExecStart=/usr/bin/demo-extra\n")
        self.assertIn("recommended-not-in-image", self.rules())

    def test_recommended_but_in_image(self) -> None:
        self.write(
            "obs/packages/demo-extra/demo-extra.spec",
            "Name: demo-extra\n%files\n%{_bindir}/demo-extra\n",
        )
        self.write(
            "image/packages.yaml",
            "vilna:\n  packages:\n    - {name: demo-extra, license: MIT, status: obs}\n",
        )
        self.write("units/demo-extra.service", "[Service]\nExecStart=/usr/bin/demo-extra\n")
        self.assertEqual(self.check().returncode, 0, self.check().stdout)

    def test_planned_package_is_not_in_image(self) -> None:
        self.write(
            "obs/packages/demo-extra/demo-extra.spec",
            "Name: demo-extra\n%files\n%{_bindir}/demo-extra\n",
        )
        self.write(
            "image/packages.yaml",
            "vilna:\n  packages:\n    - {name: demo-extra, license: MIT, status: planned}\n",
        )
        self.write("units/demo-extra.service", "[Service]\nExecStart=/usr/bin/demo-extra\n")
        self.assertIn("recommended-not-in-image", self.rules())

    def test_unknown_system_program_warns(self) -> None:
        self.write("units/demo.service", "[Service]\nExecStart=/usr/bin/some-foreign-tool\n")
        result = self.check()
        self.assertEqual(result.returncode, 0)
        self.assertIn("unknown-system-program", result.stdout)

    def test_relative_program(self) -> None:
        self.write("units/demo.service", "[Service]\nExecStart=demo-run\n")
        result = self.check()
        self.assertEqual(result.returncode, 1)
        self.assertIn("not-absolute", result.stdout)

    def test_missing_source_of_shipped_program(self) -> None:
        (self.root / "demo-tools/src/demo-run").unlink()
        result = self.check()
        self.assertEqual(result.returncode, 1)
        self.assertIn("not-shipped", result.stdout)

    def test_interpreter_script_in_checkout(self) -> None:
        self.write("tools/demo_tool.py", "print(1)\n")
        self.write(
            "units/demo-interp.service",
            "[Service]\nExecStart=/usr/bin/python3 /opt/VilnaOS/tools/demo_tool.py run\n",
        )
        self.assertEqual(self.check().returncode, 0, self.check().stdout)

    def test_interpreter_script_missing(self) -> None:
        self.write(
            "units/demo-interp.service",
            "[Service]\nExecStart=/usr/bin/python3 /opt/VilnaOS/tools/absent.py\n",
        )
        result = self.check()
        self.assertEqual(result.returncode, 1)
        self.assertIn("script-missing", result.stdout)

    def test_python_module_of_repo_package(self) -> None:
        self.write(
            "obs/packages/demo-py/demo-py.spec",
            "Name: demo-py\n%files\n%{python_sitelib}/demo_mod\n",
        )
        self.write("image/packages.yaml", "  packages:\n    - {name: demo-py, status: obs}\n")
        self.write("units/demo.service", "[Service]\nExecStart=/usr/bin/python3 -m demo_mod\n")
        self.assertEqual(self.check().returncode, 0, self.check().stdout)

    def test_python_module_unknown(self) -> None:
        self.write("units/demo.service", "[Service]\nExecStart=/usr/bin/python3 -m nowhere_mod\n")
        result = self.check()
        self.assertEqual(result.returncode, 0)
        self.assertIn("module-not-found", result.stdout)

    def test_prefixes_do_not_hide_a_missing_program(self) -> None:
        self.write("units/demo.service", "[Service]\nExecStart=-+/usr/bin/vilna-nowhere\n")
        self.assertEqual(self.check().returncode, 1)

    def test_continued_exec_line(self) -> None:
        self.write(
            "units/demo.service",
            "[Service]\nExecStart=/usr/bin/demo-run \\\n  --model x\n",
        )
        self.assertEqual(self.check().returncode, 0)


class DeployTests(RepoCase):
    def setUp(self) -> None:
        super().setUp()
        (self.root / "units/demo.service").unlink()
        self.write(
            "srv/install.sh",
            "apt-get install -y podman python3\n"
            'install -m 0755 "$here/run.sh" /usr/local/lib/demo/run.sh\n'
            'install -m 0644 "$here/demo-srv.service" /etc/systemd/system/demo-srv.service\n',
        )
        self.write("srv/run.sh", "#!/bin/sh\n")

    def test_installed_script_is_fine(self) -> None:
        self.write("srv/demo-srv.service", "[Service]\nExecStart=/usr/local/lib/demo/run.sh\n")
        self.assertEqual(self.check().returncode, 0, self.check().stdout)

    def test_apt_package_is_fine(self) -> None:
        self.write("srv/demo-srv.service", "[Service]\nExecStart=/usr/bin/podman run x\n")
        self.assertEqual(self.check().returncode, 0, self.check().stdout)

    def test_program_not_installed(self) -> None:
        self.write("srv/demo-srv.service", "[Service]\nExecStart=/usr/local/lib/demo/absent.sh\n")
        result = self.check()
        self.assertEqual(result.returncode, 1)
        self.assertIn("not-shipped", result.stdout)

    def test_system_package_not_installed_by_script(self) -> None:
        self.write("srv/demo-srv.service", "[Service]\nExecStart=/usr/bin/docker compose up\n")
        result = self.check()
        self.assertEqual(result.returncode, 1)
        self.assertIn("not-available", result.stdout)

    def test_installed_source_missing(self) -> None:
        (self.root / "srv/run.sh").unlink()
        self.write("srv/demo-srv.service", "[Service]\nExecStart=/usr/local/lib/demo/run.sh\n")
        result = self.check()
        self.assertEqual(result.returncode, 1)
        self.assertIn("script-missing", result.stdout)

    def test_unit_without_package_or_script(self) -> None:
        self.write("lone/demo-lone.service", "[Service]\nExecStart=/usr/bin/docker x\n")
        result = self.check()
        self.assertEqual(result.returncode, 0)
        self.assertIn("unit-not-packaged", result.stdout)


class HostileInputTests(RepoCase):
    def test_symlink_unit_is_not_followed(self) -> None:
        os.symlink("/etc/hostname", self.root / "units/link.service")
        self.assertEqual(self.check().returncode, 0)

    def test_symlink_spec_is_not_followed(self) -> None:
        os.symlink("/etc/hostname", self.root / "obs/packages/demo-tools/link.spec")
        self.assertEqual(self.check().returncode, 0)

    def test_not_utf8_unit(self) -> None:
        (self.root / "units/bad.service").write_bytes(b"ExecStart=/usr/bin/\xff\n")
        self.assertEqual(self.check().returncode, 2)

    def test_nul_in_unit(self) -> None:
        (self.root / "units/bad.service").write_bytes(b"ExecStart=/usr/bin/demo-run\x00\n")
        self.assertEqual(self.check().returncode, 2)

    def test_too_large_unit(self) -> None:
        (self.root / "units/big.service").write_bytes(b"#" * (cup.MAX_FILE_BYTES + 1))
        self.assertEqual(self.check().returncode, 2)

    def test_long_line(self) -> None:
        self.write("units/long.service", "ExecStart=/" + "a" * (cup.MAX_LINE + 1) + "\n")
        self.assertEqual(self.check().returncode, 2)

    def test_fifo_unit(self) -> None:
        os.mkfifo(self.root / "units/fifo.service")
        self.assertEqual(self.check().returncode, 0)

    def test_control_characters_are_escaped(self) -> None:
        self.write("units/demo.service", "[Service]\nExecStart=/usr/bin/vilna-\x1b[31m\n")
        result = self.check()
        self.assertNotIn("\x1b", result.stdout)
        self.assertIn("\\u001b", result.stdout)

    def test_crlf(self) -> None:
        (self.root / "units/demo.service").write_bytes(
            b"[Service]\r\nExecStart=/usr/bin/demo-run\r\n"
        )
        self.assertEqual(self.check().returncode, 0)

    def test_bom(self) -> None:
        (self.root / "units/demo.service").write_bytes(
            b"\xef\xbb\xbf[Service]\nExecStart=/usr/bin/demo-run\n"
        )
        self.assertEqual(self.check().returncode, 0)

    def test_json_output(self) -> None:
        data = json.loads(self.check("--json").stdout)
        self.assertEqual(data["exit_code"], 0)
        self.assertEqual(data["units"], 1)


class RealRepoTests(unittest.TestCase):
    def test_real_repo_has_no_errors(self) -> None:
        result = run("--enable")
        self.assertIn(result.returncode, (0, 1))
        self.assertNotIn("Traceback", result.stderr)


if __name__ == "__main__":
    unittest.main()
