#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Tests of tools/check_rpm_scriptlets.py (D187): the spec and shell readers, every rule with a
scriptlet that passes and one that fails, hostile spec files, the 15 languages and the command
line. Run: python3 tools/test_check_rpm_scriptlets.py   (or pytest). Nothing here touches the
network; every package, user and path is invented (demo-*, example.test)."""

from __future__ import annotations

import ast
import contextlib
import io
import json
import os
import random
import re
import struct
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import check_rpm_scriptlets as cs  # noqa: E402
import quality_report as qr  # noqa: E402

SOURCE = HERE / "check_rpm_scriptlets.py"
ROOT = HERE.parent
IS_ROOT = hasattr(os, "geteuid") and os.geteuid() == 0
LANGS = (
    "uk", "en", "es", "pl", "de", "fr", "it", "ro",
    "cs", "lt", "ca", "ca@valencia", "gl", "eu", "pt",
)  # fmt: skip

HEAD = "Name:           demo-pkg\nVersion:        1.0\nBuildRequires:  systemd-rpm-macros\n"


def spec(body: str, head: str = HEAD, name: str = "demo-pkg") -> str:
    """A spec with the given scriptlets; head replaces the default preamble."""
    return head.replace("demo-pkg", name) + "%description\nDemo.\n" + body + "%changelog\n"


def run_main(*argv: str) -> tuple[int, str, str]:
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        code = cs.main(list(argv))
    return code, out.getvalue(), err.getvalue()


class Tmp(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self._tmp.name)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def write(self, name: str, text: str | bytes) -> str:
        path = self.dir / name
        path.parent.mkdir(parents=True, exist_ok=True)
        if isinstance(text, bytes):
            path.write_bytes(text)
        else:
            path.write_text(text, encoding="utf-8")
        return str(path)

    def lint(self, text: str | bytes, name: str = "demo-pkg.spec", notes: bool = False):
        path = self.write(name, text)
        return cs.lint_files([(path, name)], notes)[0]

    def found(self, text: str | bytes, notes: bool = False) -> list[tuple[str, str, int]]:
        return [(f.rule, f.severity, f.line) for f in self.lint(text, notes=notes).findings]

    def rules(self, text: str | bytes, notes: bool = False) -> set[str]:
        return {f.rule for f in self.lint(text, notes=notes).findings}


class GoodSpecs(Tmp):
    def test_a_spec_without_scriptlets_has_no_finding(self):
        self.assertEqual(self.found(spec("%build\nmake\n%install\nmake install\n")), [])

    def test_macros_of_systemd_with_buildrequires_pass(self):
        body = (
            "%pre\n%service_add_pre demo.service\n%post\n%service_add_post demo.service\n"
            "%preun\n%service_del_preun demo.service\n%postun\n%service_del_postun demo.service\n"
        )
        self.assertEqual(self.found(spec(body)), [])

    def test_useradd_after_getent_or_with_or_true_passes(self):
        for line in (
            "getent passwd demo >/dev/null || useradd -r demo",
            "useradd -r demo || :",
            "useradd -r demo || true",
            "if ! getent passwd demo >/dev/null; then\n  useradd -r demo\nfi",
            "getent group demo >/dev/null || groupadd -r demo",
        ):
            self.assertNotIn("user-add", self.rules(spec(f"%pre\n{line}\n")), line)

    def test_systemctl_guarded_or_after_a_live_check_passes(self):
        for body in (
            "systemctl daemon-reload || :",
            "if [ -d /run/systemd/system ]; then\n  systemctl daemon-reload\nfi\n:",
            "[ -d /run/systemd/system ] && systemctl try-restart demo.service || :",
        ):
            self.assertNotIn("systemd-call", self.rules(spec(f"%post\n{body}\n")), body)

    def test_chmod_on_a_tested_or_created_path_passes(self):
        for body in (
            "chmod 644 /etc/demo.conf || :",
            "[ -e /etc/demo.conf ] && chmod 644 /etc/demo.conf",
            "if [ -d /var/lib/demo ]; then\n  chown demo /var/lib/demo\nfi\n:",
            "mkdir -p /var/lib/demo\nchmod 750 /var/lib/demo\n:",
        ):
            self.assertNotIn("path-change", self.rules(spec(f"%post\n{body}\n")), body)

    def test_comments_are_not_commands(self):
        body = "%pre\n# useradd -r demo\n# curl https://example.test/\n   # systemctl restart x\n"
        self.assertEqual(self.found(spec(body)), [])

    def test_text_in_quotes_is_not_a_command(self):
        body = "%pre\necho 'useradd -r demo; curl x'\necho \"systemctl restart y\"\n"
        self.assertEqual(self.rules(spec(body)) - {"lookalike"}, set())

    def test_crlf_line_ends_are_read(self):
        text = spec("%pre\nuseradd -r demo\n").replace("\n", "\r\n")
        self.assertIn(("user-add", "error", 7), self.found(text.encode()))

    def test_the_real_repo_specs_have_no_error(self):
        paths = [(str(ROOT / n), n) for n in cs.tracked_specs(ROOT)]
        self.assertGreaterEqual(len(paths), 40)
        results = cs.lint_files(paths, notes=True)
        errors = [f for r in results for f in r.findings if f.severity == cs.ERROR]
        self.assertEqual(errors, [])


class UserAdd(Tmp):
    def test_useradd_without_getent_in_pre_is_an_error(self):
        self.assertIn(("user-add", "error", 7), self.found(spec("%pre\nuseradd -r demo\n")))

    def test_useradd_in_post_is_a_warning(self):
        self.assertIn(("user-add", "warning", 7), self.found(spec("%post\nuseradd -r demo\n")))

    def test_groupadd_adduser_addgroup(self):
        for cmd in ("groupadd -r demo", "adduser --system demo", "addgroup --system demo"):
            self.assertIn("user-add", self.rules(spec(f"%pre\n{cmd}\n")), cmd)

    def test_a_getent_for_another_name_does_not_count(self):
        body = "%pre\ngetent passwd other >/dev/null || :\nuseradd -r demo\n"
        self.assertIn(("user-add", "error", 8), self.found(spec(body)))

    def test_a_getent_after_useradd_does_not_count(self):
        body = "%pre\nuseradd -r demo\ngetent passwd demo\n:\n"
        self.assertIn("user-add", self.rules(spec(body)))

    def test_full_path_and_options_with_values(self):
        body = "%pre\n/usr/sbin/useradd -r -u 456 -g demo -d /var/lib/demo -s /sbin/nologin demo\n"
        findings = [f for f in self.lint(spec(body)).findings if f.rule == "user-add"]
        self.assertEqual(len(findings), 1)
        self.assertIn("for demo ", findings[0].text() + " ")

    def test_preun_is_stopping_too(self):
        self.assertIn(("user-add", "error", 7), self.found(spec("%preun\nuseradd -r demo\n")))

    def test_subshell_and_prefix(self):
        self.assertIn("user-add", self.rules(spec("%pre\n( useradd -r demo )\n")))
        self.assertIn("user-add", self.rules(spec("%pre\n! useradd -r demo && :\n")))


class Systemd(Tmp):
    def test_systemctl_without_guard_in_pre_is_an_error(self):
        self.assertIn(
            ("systemd-call", "error", 7), self.found(spec("%pre\nsystemctl daemon-reload\n:"))
        )

    def test_systemctl_without_guard_in_post_is_a_warning(self):
        rules = self.found(spec("%post\nsystemctl daemon-reload\n:\n"))
        self.assertIn(("systemd-call", "warning", 7), rules)

    def test_udevadm_and_tmpfiles(self):
        self.assertIn("systemd-call", self.rules(spec("%post\nudevadm trigger\n:\n")))
        self.assertIn("systemd-call", self.rules(spec("%post\nsystemd-tmpfiles --create\n:\n")))

    def test_macros_without_buildrequires_are_a_warning(self):
        head = "Name:           demo-pkg\nVersion:        1.0\n"
        got = self.found(spec("%post\n%systemd_post demo.service\n", head=head))
        self.assertEqual(got, [("systemd-macros", "warning", 6)])

    def test_each_systemd_macro_family(self):
        head = "Name:           demo-pkg\nVersion:        1.0\n"
        for macro in (
            "%systemd_preun demo.service", "%{systemd_postun demo.service}",
            "%systemd_user_post demo.service", "%service_add_pre demo.service",
            "%service_del_postun_without_restart demo.service", "%tmpfiles_create demo.conf",
            "%{?systemd_post demo.service}",
        ):  # fmt: skip
            self.assertIn("systemd-macros", self.rules(spec(f"%post\n{macro}\n", head=head)), macro)

    def test_buildrequires_with_a_version_counts(self):
        head = "Name:           demo-pkg\nBuildRequires:  systemd-rpm-macros >= 10\n"
        self.assertNotIn("systemd-macros", self.rules(spec("%post\n%systemd_post x\n", head=head)))

    def test_a_macro_in_a_comment_does_not_count(self):
        head = "Name:           demo-pkg\n"
        self.assertNotIn(
            "systemd-macros", self.rules(spec("%post\n# %systemd_post x\n", head=head))
        )


class Paths(Tmp):
    def test_chmod_on_a_path_that_may_be_missing(self):
        self.assertIn(("path-change", "error", 7), self.found(spec("%pre\nchmod 644 /etc/demo\n:")))
        self.assertIn(
            ("path-change", "warning", 7), self.found(spec("%post\nchown demo /etc/demo\n:"))
        )

    def test_chgrp_and_setfacl(self):
        self.assertIn("path-change", self.rules(spec("%post\nchgrp demo /srv/demo\n:\n")))
        self.assertIn("path-change", self.rules(spec("%post\nsetfacl -m u:x:r /srv/demo\n:\n")))

    def test_owner_operand_is_not_a_path(self):
        body = "%post\n[ -e /srv/demo ] && chown demo:demo /srv/demo\n:\n"
        self.assertNotIn("path-change", self.rules(spec(body)))

    def test_recursive_and_options(self):
        self.assertIn("path-change", self.rules(spec("%post\nchown -R -- demo /srv/demo\n:\n")))

    def test_home(self):
        for path in ("/home/user/.config", "/home", "~demo/.cache", "/var/home"):
            got = self.rules(spec(f"%post\nls {path} || :\n"))
            if path == "/var/home":
                self.assertNotIn("home", got)
            else:
                self.assertIn("home", got, path)


class ErrexitAndStatus(Tmp):
    def test_set_e_with_a_command_that_can_fail(self):
        body = "%pre\nset -e\ngrep -q x /etc/demo\n:\n"
        self.assertIn(("errexit", "error", 7), self.found(spec(body)))

    def test_set_euo_pipefail(self):
        self.assertIn(
            "errexit", self.rules(spec("%post\nset -euo pipefail\nrm -f /x\nfalse\n:\n")) | set()
        )
        self.assertIn("errexit", self.rules(spec("%post\nset -o errexit\ncat /etc/demo\n:\n")))

    def test_set_e_with_handled_commands_passes(self):
        for body in (
            "set -e\ngrep -q x /etc/demo || :\n",
            "set -e\nif grep -q x /etc/demo; then\n  echo yes\nfi\n",
            "set -e\ngrep -q x /etc/demo && echo yes\n",
            "set -e\necho start\nset +e\n",
            "set -e\necho only\n",
        ):
            self.assertNotIn("errexit", self.rules(spec(f"%post\n{body}")), body)

    def test_exit_nonzero(self):
        self.assertIn(("exit-nonzero", "error", 7), self.found(spec("%pre\nexit 1\n")))
        self.assertIn(("exit-nonzero", "warning", 7), self.found(spec("%postun\nexit 2\n")))

    def test_exit_zero_passes(self):
        self.assertEqual(self.found(spec("%pre\nuseradd x || :\nexit 0\n")), [])

    def test_last_status_of_a_command_that_can_fail(self):
        self.assertIn(
            ("last-status", "warning", 7), self.found(spec("%post\ngrep -q x /etc/demo\n"))
        )
        self.assertNotIn("last-status", self.rules(spec("%post\ngrep -q x /etc/demo || :\n")))
        self.assertNotIn("last-status", self.rules(spec("%post\ngrep -q x /etc/demo\nexit 0\n")))

    def test_unbalanced_shell_syntax(self):
        for body in ("if [ -e /x ]; then\n  echo y\n", "(\necho y\n", "for f in a; do\n echo $f\n",
                     "{ echo y\n", "fi\n"):  # fmt: skip
            self.assertIn("shell-syntax", self.rules(spec(f"%pre\n{body}")), body)

    def test_balanced_shell_syntax_passes(self):
        body = "%pre\nif true; then\n  for f in a b; do\n    ( echo $f )\n  done\nfi\n{ echo z; }\n"
        self.assertNotIn("shell-syntax", self.rules(spec(body)))

    def test_case_is_not_checked_for_balance_of_parens(self):
        body = "%pre\ncase $1 in\n  1) echo one ;;\n  *) echo more ;;\nesac\n"
        self.assertNotIn("shell-syntax", self.rules(spec(body)))


class Network(Tmp):
    def test_network_commands(self):
        for cmd in (
            "curl https://example.test/",
            "wget https://example.test/x",
            "nc example.test 80",
                    "ssh example.test true", "zypper -n refresh", "git clone https://example.test/r",
                    "flatpak install flathub org.example.App"):  # fmt: skip
            got = self.found(spec(f"%pre\n{cmd} || :\n"))
            self.assertIn("network", {r for r, _, _ in got}, cmd)

    def test_network_in_post_is_a_warning(self):
        self.assertIn(
            ("network", "warning", 7), self.found(spec("%post\ncurl https://example.test/\n"))
        )

    def test_flatpak_without_network_passes(self):
        self.assertNotIn("network", self.rules(spec("%post\nflatpak override --system || :\n")))


class OtherOwner(Tmp):
    MAKER = (
        "Name:           demo-maker\n%pre\ngetent passwd demo-svc || useradd -r demo-svc\n"
        "%changelog\n"
    )

    def run_pair(self, user_body: str, requires: str = "") -> set[str]:
        a = self.write("demo-maker.spec", self.MAKER)
        b = self.write(
            "demo-user.spec", f"Name: demo-user\n{requires}%post\n{user_body}\n%changelog\n"
        )
        results = cs.lint_files([(a, "demo-maker.spec"), (b, "demo-user.spec")])
        return {f.rule for f in results[1].findings}

    def test_a_user_of_another_package_without_requires_pre(self):
        self.assertIn("other-owner", self.run_pair("chown demo-svc /var/lib/demo-user || :"))

    def test_requires_pre_makes_it_pass(self):
        self.assertNotIn(
            "other-owner",
            self.run_pair("chown demo-svc /var/lib/demo-user || :", "Requires(pre): demo-maker\n"),
        )

    def test_plain_requires_is_not_enough(self):
        self.assertIn(
            "other-owner",
            self.run_pair("chown demo-svc /var/lib/demo-user || :", "Requires: demo-maker\n"),
        )

    def test_usermod_group(self):
        self.assertIn("other-owner", self.run_pair("usermod -aG demo-svc someone || :"))

    def test_one_file_alone_cannot_know_other_packages(self):
        b = self.write("demo-user.spec", "Name: demo-user\n%post\nchown demo-svc /x || :\n")
        rules = {f.rule for f in cs.lint_files([(b, "demo-user.spec")])[0].findings}
        self.assertNotIn("other-owner", rules)

    def test_sysusers_of_the_repo_are_read(self):
        paths = [(str(ROOT / n), n) for n in cs.tracked_specs(ROOT)]
        owners = {}
        for path, display in paths:
            sp = cs.parse_spec(Path(path).read_text(encoding="utf-8").splitlines(), path, display)
            cs.collect_users(sp)
            owners[sp.name] = sp.users
        self.assertIn("vilna-llm", owners.get("gloxi", set()))
        self.assertIn("sandro", owners.get("sandro", set()))


class Bodies(Tmp):
    def test_dash_f_file_next_to_the_spec_is_read(self):
        self.write("demo.pre", "useradd -r demo\n")
        got = self.found(spec("%pre -f demo.pre\n"))
        self.assertIn(("user-add", "error", 1), got)

    def test_dash_f_file_missing_is_a_warning(self):
        self.assertIn("file-body", self.rules(spec("%pre -f nowhere.pre\n")))

    def test_generated_body_is_a_note(self):
        text = spec(
            "%build\n%sysusers_generate_pre demo.sysusers demo demo.conf\n%pre -f demo.pre\n"
        )
        self.assertNotIn("file-body", self.rules(text))
        self.assertIn("generated", self.rules(text, notes=True))

    def test_dash_f_cannot_escape_the_folder(self):
        outside = self.dir / "secret.pre"
        outside.write_text("useradd -r leaked\n")
        sub = self.dir / "pkg"
        sub.mkdir()
        path = sub / "demo-pkg.spec"
        for name in ("../secret.pre", "/etc/hostname", "%{SOURCE1}"):
            path.write_text(spec(f"%pre -f {name}\n"))
            rules = {f.rule for f in cs.lint_files([(str(path), "pkg/demo-pkg.spec")])[0].findings}
            self.assertNotIn("user-add", rules, name)

    def test_dash_f_symlink_is_not_followed(self):
        target = self.write("real.pre", "useradd -r demo\n")
        os.symlink(target, self.dir / "link.pre")
        self.assertNotIn("user-add", self.rules(spec("%pre -f link.pre\n")))

    def test_lua_scriptlet(self):
        got = self.rules(spec("%post -p <lua>\nuseradd = 1\n"), notes=True)
        self.assertIn("lua-body", got)
        self.assertNotIn("user-add", got)
        self.assertIn("lua-exec", self.rules(spec('%post -p <lua>\nrpm.execute("x")\n')))

    def test_other_interpreter(self):
        self.assertIn("interpreter", self.rules(spec("%post -p /usr/bin/perl\nprint 1\n")))

    def test_subpackage_scriptlets(self):
        text = spec(
            "%package tools\nSummary: t\n%pre tools\nuseradd -r demo\n%post -n demo-other\n"
        )
        parsed = cs.parse_spec(text.splitlines(), "x", "x")
        kinds = {(s.kind, s.package) for s in parsed.scriptlets}
        self.assertIn(("pre", "demo-pkg-tools"), kinds)
        self.assertIn(("post", "demo-other"), kinds)
        self.assertIn("user-add", self.rules(text))

    def test_repeated_scriptlet(self):
        self.assertIn("repeated-scriptlet", self.rules(spec("%post\n:\n%post\n:\n")))
        self.assertNotIn(
            "repeated-scriptlet",
            self.rules(spec("%post\n:\n%post tools\n:\n%package tools\nSummary: t\n")),
        )

    def test_changelog_is_not_a_scriptlet(self):
        text = (
            HEAD + "%post\n:\n%changelog\n"
            "* Mon Jan 01 2026 Nobody <nobody@example.test>\nuseradd -r demo\n"
        )
        self.assertNotIn("user-add", self.rules(text))

    def test_macros_are_expanded(self):
        text = "%global adder useradd\n" + spec(
            "%pre\n%{adder} -r demo\n%if 0%{?suse_version}\n%endif\n"
        )
        self.assertIn("user-add", self.rules(text))
        text = "%define u demo\n" + spec("%pre\nuseradd -r %{u}\n")
        findings = [f for f in self.lint(text).findings if f.rule == "user-add"]
        self.assertIn("demo", findings[0].text())

    def test_triggers_are_read(self):
        self.assertIn(
            "network", self.rules(spec("%triggerin -- other\ncurl https://example.test/ || :\n"))
        )


class Hostile(Tmp):
    def test_nul_byte(self):
        got = self.found(spec("%pre\nuseradd -r demo\n").encode() + b"\0\n")
        self.assertIn("encoding", {r for r, _, _ in got})

    def test_nul_inside_a_command_does_not_hide_it(self):
        data = spec("%pre\nuseradd -r demo\n").encode().replace(b"useradd", b"user\0add")
        self.assertIn("encoding", self.rules(data))

    def test_bom(self):
        self.assertIn(
            ("encoding", "error", 1), self.found(b"\xef\xbb\xbf" + spec("%pre\n:\n").encode())
        )

    def test_not_utf8(self):
        self.assertIn("encoding", self.rules(spec("%pre\n# \n").encode() + b"\xff\xfe\n"))

    def test_long_line(self):
        got = self.found(spec("%pre\necho " + "a" * 20000 + "\nuseradd -r demo\n"))
        self.assertIn("limit", {r for r, _, _ in got})
        self.assertIn("user-add", {r for r, _, _ in got})

    def test_big_file(self):
        data = spec("%pre\n:\n").encode() + b"# " + b"x" * (cs.MAX_BYTES + 10)
        self.assertIn(("limit", "error", 0), self.found(data))

    def test_many_lines(self):
        text = spec("%pre\n" + ":\n" * (cs.MAX_LINES + 5))
        self.assertIn("limit", self.rules(text))

    def test_macros_inside_macros(self):
        text = "%define a %{b}\n%define b %{c}\n%define c useradd\n" + spec("%pre\n%{a} -r demo\n")
        self.assertIn("user-add", self.rules(text))

    def test_macro_cycle_ends(self):
        text = "%define a %{b}\n%define b %{a}\n" + spec("%pre\n%{a} -r demo\n:\n")
        self.rules(text)  # must end

    def test_deep_macros(self):
        text = spec("%pre\n" + "%{" * 40 + "x" + "}" * 40 + "\n")
        self.assertIn("limit", self.rules(text))

    def test_deep_parentheses(self):
        text = spec("%pre\n" + "(" * 40 + "useradd -r demo" + ")" * 40 + "\n")
        self.assertIn("limit", self.rules(text))

    def test_deep_command_substitution(self):
        text = spec("%pre\necho " + "$(" * 40 + "id" + ")" * 40 + "\n")
        self.assertIn("limit", self.rules(text))

    def test_unicode_confusables_in_commands(self):
        for word in ("user\u0430dd", "syst\u0435mctl", "\u0441url", "us\uff45radd"):
            self.assertIn("lookalike", self.rules(spec(f"%pre\n{word} -r demo || :\n")), word)

    def test_unicode_confusables_in_section_names(self):
        got = self.found(spec("%pr\u0435\nuseradd -r demo\n"))
        self.assertIn("lookalike", {r for r, _, _ in got})

    def test_hidden_characters(self):
        self.assertIn("hidden-chars", self.rules(spec("%pre\nuseradd\u200b -r demo\n")))
        self.assertIn("hidden-chars", self.rules(spec("%pre\necho \u202edemo\n")))
        self.assertIn("hidden-chars", self.rules(spec("%pre\necho \x1b[31m\n")))

    def test_output_escapes_control_characters_from_the_file(self):
        text = spec("%pre\nuseradd -r de\u202emo\x07\n")
        path = self.write("demo-pkg.spec", text)
        err = run_main(path)[2]
        self.assertNotIn("\u202e", err)
        self.assertNotIn("\x07", err)

    def test_format_strings_in_names_are_not_evaluated(self):
        text = spec("%pre\nuseradd -r {name.__class__}\nuseradd -r %s\n")
        path = self.write("demo-pkg.spec", text)
        code, out, err = run_main(path)
        self.assertEqual(code, 1)
        self.assertIn("{name.__class__}", err)

    def test_many_findings_are_capped(self):
        text = spec("%pre\n" + "useradd -r demo\n" * (cs.MAX_FINDINGS + 20))
        result = self.lint(text)
        self.assertEqual(len(result.findings), cs.MAX_FINDINGS)
        self.assertGreater(result.skipped, 0)

    def test_random_hostile_specs_do_not_crash(self):
        rnd = random.Random(187)
        pieces = [
            "%pre",
            "%post -f x",
            "%if",
            "%endif",
            "%{",
            "}",
            "(",
            ")",
            "||",
            "&&",
            "\\",
            "'",
            '"',
            "if",
            "fi",
            "useradd",
            "\u0430",
            "%define a %{a}",
            "set -e",
            "$(",
            "%post -p <lua>",
            ";",
            "then",
            "%package",
            "-n",
            "getent passwd",
            "\t",
            "#",
        ]
        for _ in range(400):
            text = "\n".join(
                rnd.choice(pieces) + " " + rnd.choice(pieces) for _ in range(rnd.randint(0, 30))
            )
            path = self.write("r.spec", text)
            cs.lint_files([(path, "r.spec")], notes=True)

    def test_symlink_folder_fifo_and_missing(self):
        good = self.write("good.spec", spec("%pre\n:\n"))
        os.symlink(good, self.dir / "link.spec")
        self.assertIn(
            "not-regular",
            {f.rule for f in cs.lint_files([(str(self.dir / "link.spec"), "l")])[0].findings},
        )
        self.assertIn(
            "not-regular", {f.rule for f in cs.lint_files([(str(self.dir), "d")])[0].findings}
        )
        os.mkfifo(self.dir / "fifo.spec")
        self.assertIn(
            "not-regular",
            {f.rule for f in cs.lint_files([(str(self.dir / "fifo.spec"), "f")])[0].findings},
        )
        with self.assertRaises(cs.Unreadable):
            cs.lint_files([(str(self.dir / "missing.spec"), "m")])

    def test_continuation_lines(self):
        text = spec("%pre\ngetent passwd demo >/dev/null || \\\n  useradd -r demo\n")
        self.assertNotIn("user-add", self.rules(text))


class CommandLine(Tmp):
    def test_exit_codes(self):
        good = self.write("good.spec", spec("%post\n:\n"))
        bad = self.write("bad.spec", spec("%pre\nuseradd -r demo\n"))
        warn = self.write("warn.spec", spec("%post\nls /home/user\n"))
        self.assertEqual(run_main(good)[0], 0)
        self.assertEqual(run_main(bad)[0], 1)
        self.assertEqual(run_main(warn)[0], 0)
        self.assertEqual(run_main("--strict", warn)[0], 1)
        self.assertEqual(run_main("--nope", good)[0], 2)
        self.assertEqual(run_main(str(self.dir / "missing.spec"))[0], 2)
        self.assertEqual(run_main("--help")[0], 0)

    def test_too_many_files(self):
        good = self.write("good.spec", spec("%post\n:\n"))
        self.assertEqual(run_main(*([good] * (cs.MAX_FILES + 1)))[0], 2)

    def test_folder_argument(self):
        self.write("sub/a.spec", spec("%pre\nuseradd -r demo\n"))
        self.write("sub/b.txt", "useradd -r demo\n")
        code, out, _ = run_main(str(self.dir / "sub"))
        self.assertEqual(code, 1)
        self.assertTrue(out.startswith("1 files checked"))

    def test_json(self):
        bad = self.write("bad.spec", spec("%pre\nuseradd -r demo\n"))
        code, out, err = run_main("--format", "json", bad)
        data = json.loads(out)
        self.assertEqual(code, 1)
        self.assertEqual(data["errors"], 2)
        f = data["findings"][0]
        self.assertIn("user-add", {f["rule"] for f in data["findings"]})
        self.assertTrue(f["advice"])
        self.assertEqual(err, "")

    def test_text_output_format(self):
        bad = self.write("bad.spec", spec("%pre\nuseradd -r demo\n"))
        _, out, err = run_main(bad)
        self.assertRegex(err, r"bad\.spec: line 7: error: \[user-add\] .* Advice: ")
        self.assertEqual(out, "1 files checked: 2 errors, 0 warnings\n")

    def test_notes_flag(self):
        text = spec(
            "%build\n%sysusers_generate_pre demo.sysusers demo demo.conf\n%pre -f demo.pre\n"
        )
        path = self.write("demo-pkg.spec", text)
        self.assertNotIn("generated", run_main(path)[2])
        self.assertIn("generated", run_main("--notes", path)[2])

    def test_runs_as_a_script(self):
        bad = self.write("bad.spec", spec("%pre\nuseradd -r demo\n"))
        done = subprocess.run(
            [sys.executable, str(SOURCE), bad], capture_output=True, text=True, timeout=60
        )
        self.assertEqual(done.returncode, 1)

    def test_quality_report_can_run_it(self):
        result = qr.run_check(SOURCE, ROOT)
        self.assertIn(result.status, ("OK", "WARN"), result)


def write_mo(path: Path, catalog: dict[str, str]) -> None:
    """A .mo file (the format msgfmt writes), so the real gettext lookup is tested."""
    catalog = {"": "Content-Type: text/plain; charset=UTF-8\n", **catalog}
    keys_ = sorted(catalog)
    ids = strs = b""
    offsets = []
    for key in keys_:
        kb, vb = key.encode(), catalog[key].encode()
        offsets.append((len(ids), len(kb), len(strs), len(vb)))
        ids += kb + b"\0"
        strs += vb + b"\0"
    keystart = 7 * 4 + 16 * len(keys_)
    valuestart = keystart + len(ids)
    koffsets, voffsets = [], []
    for o1, l1, o2, l2 in offsets:
        koffsets += [l1, o1 + keystart]
        voffsets += [l2, o2 + valuestart]
    data = struct.pack("Iiiiiii", 0x950412DE, 0, len(keys_), 7 * 4, 7 * 4 + len(keys_) * 8, 0, 0)
    data += struct.pack(f"{len(koffsets)}i", *koffsets) + struct.pack(
        f"{len(voffsets)}i", *voffsets
    )
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data + ids + strs)


def msgids_of_source() -> set[str]:
    tree = ast.parse(SOURCE.read_text(encoding="utf-8"))
    found = set()
    for n in ast.walk(tree):
        if (
            isinstance(n, ast.Call)
            and isinstance(n.func, ast.Name)
            and n.func.id == "N_"
            and n.args
        ):
            arg = n.args[0]
            if isinstance(arg, ast.Constant):
                found.add(arg.value)
    return found


ADVICE = {  # the word "Advice:" in each language
    "uk": "Порада:", "en": "Advice:", "es": "Consejo:", "pl": "Wskazówka:", "de": "Hinweis:",
    "fr": "Conseil :", "it": "Consiglio:", "ro": "Sfat:", "cs": "Rada:", "lt": "Patarimas:",
    "ca": "Consell:", "ca@valencia": "Consell:", "gl": "Consello:", "eu": "Aholkua:",
    "pt": "Conselho:",
}  # fmt: skip
USERADD_MSG = "{scriptlet} runs {cmd} for {who} without an earlier getent check and without || :."


class Languages(Tmp):
    def install(self, lang: str, catalog: dict[str, str] | None = None) -> str:
        localedir = self.dir / "locale"
        catalog = catalog or {
            **{m: f"[{lang}] {m}" for m in msgids_of_source()},
            "Advice:": ADVICE[lang],
        }
        write_mo(localedir / lang / "LC_MESSAGES" / f"{cs.DOMAIN}.mo", catalog)
        return str(localedir)

    def bad_file(self) -> str:
        return self.write("bad.spec", spec("%pre\nuseradd -r demo\n"))

    def test_the_fifteen_languages_are_those_of_the_plan(self):
        self.assertEqual(cs.LANGUAGES, LANGS)
        self.assertEqual(len(set(LANGS)), 15)

    def test_text_in_every_language_through_the_real_gettext_lookup(self):
        path = self.bad_file()
        for lang in LANGS:
            localedir = self.install(lang)
            code, out, err = run_main("--lang", lang, "--localedir", localedir, path)
            self.assertEqual(code, 1, lang)
            self.assertIn(f"[{lang}] %pre runs useradd for demo", err, lang)
            self.assertIn(ADVICE[lang], err, lang)

    def test_json_is_english_in_every_language(self):
        path = self.bad_file()
        for lang in LANGS:
            localedir = self.install(lang)
            out = run_main("--format", "json", "--lang", lang, "--localedir", localedir, path)[1]
            messages = " ".join(f["message"] for f in json.loads(out)["findings"])
            self.assertIn("%pre runs useradd", messages, lang)

    def test_the_summary_is_the_same_in_every_language(self):
        path = self.bad_file()
        for lang in LANGS:
            localedir = self.install(lang)
            out = run_main("--lang", lang, "--localedir", localedir, path)[1]
            self.assertEqual(out, "1 files checked: 2 errors, 0 warnings\n", lang)

    def test_a_language_that_is_not_supported_is_a_wrong_call(self):
        self.assertEqual(run_main("--lang", "xx", self.bad_file())[0], 2)
        self.assertEqual(run_main("--lang", "../../etc", self.bad_file())[0], 2)

    def test_a_catalogue_of_another_language_is_not_used(self):
        localedir = self.install("pl")
        err = run_main("--lang", "cs", "--localedir", localedir, self.bad_file())[2]
        self.assertNotIn("[pl]", err)
        self.assertIn("Advice:", err)

    def test_a_translation_with_wrong_placeholders_falls_back_to_english(self):
        for broken in ("{nope}", "{", "{0}", "%s {who", "{who.__class__}"):
            localedir = self.install("ca", {USERADD_MSG: broken})
            err = run_main("--lang", "ca", "--localedir", localedir, self.bad_file())[2]
            self.assertIn("%pre runs useradd for demo", err, broken)

    def test_a_translation_cannot_inject_control_characters(self):
        localedir = self.install("de", {"Advice:": "\x1b[1mHINWEIS\u202e\x07 neu\nzeile"})
        err = run_main("--lang", "de", "--localedir", localedir, self.bad_file())[2]
        for bad in ("\x1b", "\u202e", "\x07"):
            self.assertNotIn(bad, err)
        self.assertEqual(len(err.strip().splitlines()), 2)

    def test_every_sentence_is_marked_and_has_its_placeholders(self):
        ids = msgids_of_source()
        self.assertGreater(len(ids), 30)
        for msgid in ids:
            self.assertTrue(msgid.isascii(), msgid)
            self.assertLess(len(msgid), 200, msgid)
            for name in re.findall(r"\{(\w*)\}", msgid):
                self.assertTrue(name.isidentifier(), msgid)
            self.assertEqual(msgid.count("{"), msgid.count("}"))
            msgid.format(**{n: "x" for n in re.findall(r"\{(\w+)\}", msgid)})

    def test_every_message_in_the_code_is_a_key(self):
        tree = ast.parse(SOURCE.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if (
                isinstance(node, ast.Call)
                and isinstance(node.func, ast.Attribute)
                and node.func.attr == "add"
            ):
                for arg in node.args[3:5]:
                    self.assertIsInstance(arg, ast.Call, ast.dump(arg)[:80])
                    self.assertEqual(arg.func.id, "N_")  # type: ignore[attr-defined]

    def test_shown_and_clean(self):
        self.assertEqual(cs.shown("a\x1b\u202eb"), "a\\u001b\\u202eb")
        self.assertEqual(cs.shown("x" * 200), "x" * 79 + "…")
        self.assertEqual(cs.clean(" a\x00b\u202ec\n"), "a b c")

    def test_text_of_every_language_in_comments_is_fine(self):
        words = [
            "Привіт",
            "Hello",
            "Hola",
            "Cześć",
            "Hallo",
            "Bonjour",
            "Ciao",
            "Salut",
            "Ahoj",
            "Labas",
            "Hola",
            "Kaixo",
            "Olá",
            "Γειά",
            "你好",
        ]
        for w in words:
            self.assertEqual(self.found(spec(f"%post\n# {w}\necho '{w}'\n")), [], w)


if __name__ == "__main__":
    unittest.main()
