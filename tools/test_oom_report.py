#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Tests for tools/oom_report.py (D337).

Offline, stdlib-only (unittest; pytest-compatible), no root, no network, and
journalctl is never run. All names, host names, UIDs and paths are invented
canaries that must never appear in any output.
"""

from __future__ import annotations

import ast
import io
import json
import os
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest import mock

sys.dont_write_bytecode = True

TOOLS_DIR = Path(__file__).resolve().parent
if str(TOOLS_DIR) not in sys.path:
    sys.path.insert(0, str(TOOLS_DIR))

import oom_report as oomr  # noqa: E402

FIXTURES = TOOLS_DIR / "fixtures" / "oom_report"
BASE_US = 1798545600_000000  # 2026-12-29 12:00:00 UTC

CANARIES = (
    "canaryhost",
    "canaryuser",
    "canaryproc",
    "canaryapp",
    "canary-secret",
    "4242",
    "/home/",
    "/var/home/",
    "/run/user/",
    "user-4242.slice",
    "user@4242",
)


def jline(sec: float, msg: str, **kw: object) -> str:
    d: dict[str, object] = {"__REALTIME_TIMESTAMP": str(int(BASE_US + sec * 1_000_000))}
    d["MESSAGE"] = msg
    d.update(kw)
    return json.dumps(d, ensure_ascii=False)


def kernel_kill(sec: float, pid: int, comm: str, cgroup: bool = False) -> str:
    head = "Memory cgroup out of memory" if cgroup else "Out of memory"
    return jline(
        sec,
        f"{head}: Killed process {pid} ({comm}) total-vm:1000kB, anon-rss:900kB, "
        "file-rss:0kB, shmem-rss:0kB, UID:4242 pgtables:10kB oom_score_adj:0",
        _TRANSPORT="kernel",
        SYSLOG_IDENTIFIER="kernel",
        _HOSTNAME="canaryhost",
    )


def _run_cli(
    argv: list[str], *, env: dict[str, str] | None = None, stdin: bytes | None = None
) -> tuple[int, str, str]:
    out = io.StringIO()
    err = io.StringIO()
    base_env = {k: v for k, v in os.environ.items() if k != oomr.ENV_FLAG}
    if env:
        base_env.update(env)
    patches = [mock.patch.dict(os.environ, base_env, clear=True)]
    if stdin is not None:
        fake = mock.Mock()
        fake.buffer = io.BytesIO(stdin)
        patches.append(mock.patch.object(sys, "stdin", fake))
    with redirect_stdout(out), redirect_stderr(err):
        for p in patches:
            p.start()
        try:
            code = oomr.main(argv)
        finally:
            for p in reversed(patches):
                p.stop()
    return code, out.getvalue(), err.getvalue()


def _report(text: str | bytes, lang: str = "en") -> tuple[dict, str, str]:
    data = text.encode("utf-8") if isinstance(text, str) else text
    records, stats = oomr.parse_journal(data)
    rep = oomr.build_report(records, stats, lang)
    return rep, oomr.render_text(rep), oomr.render_json(rep)


def _groups(rep: dict) -> list[dict]:
    return [g for w in rep["windows"] for g in w["groups"]]


class TempDirCase(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory(prefix="oom-report-d337-")
        self.tmp = Path(self._tmp.name)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def write(self, name: str, data: str | bytes) -> Path:
        path = self.tmp / name
        if isinstance(data, str):
            path.write_text(data, encoding="utf-8")
        else:
            path.write_bytes(data)
        return path


class TestStaticRules(unittest.TestCase):
    def test_module_file_is_next_to_tests(self) -> None:
        self.assertEqual(Path(oomr.__file__).resolve().parent, TOOLS_DIR)

    def test_ast_no_live_commands_or_network(self) -> None:
        source = (TOOLS_DIR / "oom_report.py").read_text(encoding="utf-8")
        tree = ast.parse(source)
        forbidden = {
            "socket",
            "urllib",
            "http",
            "subprocess",
            "ftplib",
            "smtplib",
            "ssl",
            "asyncio",
            "ctypes",
            "multiprocessing",
            "shutil",
        }
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    self.assertNotIn(alias.name.split(".")[0], forbidden)
            elif isinstance(node, ast.ImportFrom) and node.module:
                self.assertNotIn(node.module.split(".")[0], forbidden)
            elif isinstance(node, ast.Call):
                if isinstance(node.func, ast.Attribute) and isinstance(node.func.value, ast.Name):
                    pair = f"{node.func.value.id}.{node.func.attr}"
                    self.assertNotIn(pair, {"os.system", "os.popen", "os.execv", "os.spawnv"})
                elif isinstance(node.func, ast.Name):
                    self.assertNotIn(node.func.id, {"eval", "exec", "__import__"})

    def test_spdx_header(self) -> None:
        for name in ("oom_report.py", "test_oom_report.py"):
            head = (TOOLS_DIR / name).read_text(encoding="utf-8").splitlines()[:3]
            self.assertIn("# SPDX-License-Identifier: GPL-3.0-or-later", head)

    def test_localization_completeness_uk_en_es(self) -> None:
        for lang in oomr.SUPPORTED_LANGS:
            self.assertEqual(set(oomr.TEXTS[lang]), set(oomr.TEXTS["en"]), lang)
            for key, value in oomr.TEXTS[lang].items():
                self.assertTrue(value.strip(), f"{lang}:{key}")

    def test_fixtures_have_license_files(self) -> None:
        files = [p for p in FIXTURES.iterdir() if not p.name.endswith(".license")]
        self.assertGreaterEqual(len(files), 5)
        for p in files:
            lic = p.with_name(p.name + ".license")
            self.assertTrue(lic.is_file(), p.name)
            self.assertIn("GPL-3.0-or-later", lic.read_text(encoding="utf-8"))


class TestCliFlagAndExitCodes(TempDirCase):
    def test_disabled_by_default_returns_2(self) -> None:
        code, out, err = _run_cli([str(FIXTURES / "mixed.jsonl")])
        self.assertEqual(code, 2)
        self.assertEqual(out, "")
        self.assertIn("disabled by default", err)

    def test_enabled_by_env_flag(self) -> None:
        code, out, _ = _run_cli([str(FIXTURES / "mixed.jsonl")], env={oomr.ENV_FLAG: "1"})
        self.assertEqual(code, 1)
        self.assertIn("Firefox", out)

    def test_env_flag_other_value_stays_off(self) -> None:
        code, _, _ = _run_cli([str(FIXTURES / "mixed.jsonl")], env={oomr.ENV_FLAG: "yes"})
        self.assertEqual(code, 2)

    def test_no_stops_returns_0(self) -> None:
        code, out, _ = _run_cli(["--enable", str(FIXTURES / "empty.txt")])
        self.assertEqual(code, 0)
        self.assertIn("No program was stopped", out)

    def test_stops_return_1(self) -> None:
        code, _, _ = _run_cli(["--enable", str(FIXTURES / "kernel-short.txt")])
        self.assertEqual(code, 1)

    def test_invalid_lang_returns_2_without_echo(self) -> None:
        code, out, err = _run_cli(
            ["--enable", "--lang", "canaryuser", str(FIXTURES / "mixed.jsonl")]
        )
        self.assertEqual(code, 2)
        self.assertNotIn("canaryuser", out + err)

    def test_unknown_option_returns_2(self) -> None:
        code, _, err = _run_cli(["--enable", "--canaryuser"])
        self.assertEqual(code, 2)
        self.assertNotIn("canaryuser", err)

    def test_missing_file_returns_2_without_path(self) -> None:
        code, out, err = _run_cli(["--enable", str(self.tmp / "canaryuser" / "j.log")])
        self.assertEqual(code, 2)
        self.assertNotIn("canaryuser", out + err)

    def test_journal_given_twice_returns_2(self) -> None:
        f = str(FIXTURES / "mixed.jsonl")
        code, _, _ = _run_cli(["--enable", f, "--journal", f])
        self.assertEqual(code, 2)

    def test_stdin(self) -> None:
        data = (FIXTURES / "mixed.jsonl").read_bytes()
        code, out, _ = _run_cli(["--enable", "-"], stdin=data)
        self.assertEqual(code, 1)
        self.assertIn("Firefox", out)
        code, out2, _ = _run_cli(["--enable"], stdin=data)
        self.assertEqual(code, 1)
        self.assertEqual(out, out2)

    def test_help_works_when_disabled(self) -> None:
        code, out, _ = _run_cli(["--help"])
        self.assertEqual(code, 0)
        self.assertIn("--lang", out)


class TestFixtures(unittest.TestCase):
    def test_mixed_json_fixture(self) -> None:
        rep, text, _ = _report((FIXTURES / "mixed.jsonl").read_bytes())
        self.assertEqual(rep["stops"], 4)
        self.assertEqual(len(rep["windows"]), 3)
        names = [g["name"] for g in _groups(rep)]
        self.assertEqual(names, ["Firefox", "Gloxi", "Text Editor", "a program"])
        reasons = [g["reason"] for g in _groups(rep)]
        self.assertEqual(reasons, ["why_kernel", "why_cgroup", "why_oomd_pressure", "why_kernel"])
        self.assertIn("A Vilna service was stopped", text)

    def test_kernel_short_fixture(self) -> None:
        rep, text, _ = _report((FIXTURES / "kernel-short.txt").read_bytes())
        self.assertEqual(rep["stops"], 2)
        self.assertEqual([g["name"] for g in _groups(rep)], ["Chromium", "GNOME Shell"])
        self.assertIn("Dec 29 12:10:00", text)
        self.assertIn("The desktop itself was stopped", text)

    def test_oomd_export_fixture(self) -> None:
        rep, _, js = _report((FIXTURES / "oomd-export.export").read_bytes())
        self.assertEqual(rep["stops"], 3)
        groups = _groups(rep)
        self.assertEqual([g["name"] for g in groups], ["Firefox", "Text Editor", "Vilna reminders"])
        self.assertEqual(groups[0]["reason"], "why_oomd_swap")
        self.assertEqual(groups[1]["reason"], "why_oomd")
        self.assertEqual(groups[2]["reason"], "why_unit")
        self.assertIn('"export"', js)

    def test_empty_fixture(self) -> None:
        rep, text, _ = _report((FIXTURES / "empty.txt").read_bytes())
        self.assertEqual(rep["stops"], 0)
        self.assertEqual(rep["advice"], [])
        self.assertIn("No program was stopped", text)

    def test_all_languages_for_mixed_fixture(self) -> None:
        data = (FIXTURES / "mixed.jsonl").read_bytes()
        _, uk, _ = _report(data, "uk")
        _, en, _ = _report(data, "en")
        _, es, _ = _report(data, "es")
        self.assertIn("Звіт про брак пам'яті", uk)
        self.assertIn("якась програма", uk)
        self.assertIn("Out-of-memory report", en)
        self.assertIn("Informe de falta de memoria", es)
        self.assertIn("un programa", es)


class TestRecognition(unittest.TestCase):
    def test_kernel_invoked_detail_and_kill_are_one_stop(self) -> None:
        text = "\n".join(
            [
                jline(0, "firefox invoked oom-killer: gfp_mask=0x0, order=0", _TRANSPORT="kernel"),
                jline(
                    0,
                    "oom-kill:constraint=CONSTRAINT_NONE,nodemask=(null),global_oom,"
                    "task_memcg=/user.slice/user-4242.slice,task=firefox,pid=50,uid=4242",
                    _TRANSPORT="kernel",
                ),
                kernel_kill(0, 50, "firefox"),
            ]
        )
        rep, _, _ = _report(text)
        self.assertEqual(rep["stops"], 1)

    def test_invoked_only_reports_unknown_victim(self) -> None:
        rep, text, _ = _report(
            jline(0, "canaryproc invoked oom-killer: gfp_mask=0x0", _TRANSPORT="kernel")
        )
        self.assertEqual(rep["stops"], 1)
        self.assertIn("a program", text)
        self.assertNotIn("canaryproc", text)

    def test_cgroup_memory_max(self) -> None:
        rep, _, _ = _report(
            jline(
                0,
                "oom-kill:constraint=CONSTRAINT_MEMCG,nodemask=(null),oom_memcg=/system.slice/gloxi.slice,"
                "task_memcg=/system.slice/vilna-llm.service,task=llama-server,pid=77,uid=4242",
                _TRANSPORT="kernel",
            )
            + "\n"
            + kernel_kill(0, 77, "llama-server", cgroup=True)
        )
        groups = _groups(rep)
        self.assertEqual(len(groups), 1)
        self.assertEqual(groups[0]["name"], "Gloxi")
        self.assertEqual(groups[0]["reason"], "why_cgroup")

    def test_oomd_short_format_swap(self) -> None:
        line = (
            "Dec 29 13:00:00 canaryhost systemd-oomd[600]: Killed /user.slice/user-4242.slice/"
            "user@4242.service/app.slice/app-flatpak-org.videolan.vlc-77.scope due to swap used "
            "(92.10%) being more than 90.00%"
        )
        rep, text, _ = _report(line)
        self.assertEqual(_groups(rep)[0]["name"], "VLC")
        self.assertEqual(_groups(rep)[0]["reason"], "why_oomd_swap")
        self.assertNotIn("canaryhost", text)

    def test_unit_results(self) -> None:
        text = "\n".join(
            [
                "2026-12-29T13:00:00+0100 canaryhost systemd[1]: vilna-reminders.service: "
                "Failed with result 'oom-kill'.",
                "2026-12-29T13:00:01+0100 canaryhost systemd[1400]: "
                "app-gnome-org.gnome.Nautilus-12.scope: A process of this unit has been "
                "killed by the OOM killer.",
            ]
        )
        rep, _, _ = _report(text)
        groups = _groups(rep)
        self.assertEqual([g["name"] for g in groups], ["Vilna reminders", "Files"])
        self.assertEqual(groups[0]["times"], ["2026-12-29 12:00:00"])

    def test_unit_result_joins_kernel_kill_of_same_scope(self) -> None:
        text = "\n".join(
            [
                kernel_kill(0, 50, "firefox"),
                jline(
                    2,
                    "app-flatpak-org.mozilla.firefox-3120.scope: Failed with result 'oom-kill'.",
                    _COMM="systemd",
                    _SYSTEMD_USER_UNIT="app-flatpak-org.mozilla.firefox-3120.scope",
                ),
            ]
        )
        rep, _, _ = _report(text)
        self.assertEqual(rep["stops"], 1)

    def test_scope_and_comm_aliases_share_a_name(self) -> None:
        self.assertEqual(
            oomr.program_from_unit("app-flatpak-org.mozilla.firefox-3120.scope"), "Firefox"
        )
        self.assertEqual(
            oomr.program_from_unit("app-gnome-org.gnome.TextEditor-1.scope"), "Text Editor"
        )
        self.assertEqual(oomr.program_from_comm("gnome-text-editor"), "Text Editor")
        self.assertEqual(oomr.program_from_unit("gloxi@canaryuser.service"), "Gloxi")
        self.assertIsNone(oomr.program_from_unit("session-3.scope"))
        self.assertIsNone(oomr.program_from_comm("canaryproc"))

    def test_message_from_other_program_is_not_oomd(self) -> None:
        line = jline(
            0,
            "Killed /user.slice/user-4242.slice/app.slice/app-gnome-loupe-5.scope due to "
            "memory pressure for /user.slice being 60% > 50%",
            _COMM="canaryproc",
        )
        rep, _, _ = _report(line)
        self.assertEqual(rep["stops"], 0)

    def test_unknown_messages_ignored(self) -> None:
        text = "\n".join(
            [
                jline(0, "Started Session 3 of User canaryuser.", _COMM="systemd"),
                "random text without a journal prefix",
                jline(1, "Out of memory: Kill process 5 (firefox)", _TRANSPORT="kernel"),
            ]
        )
        rep, _, _ = _report(text)
        self.assertEqual(rep["stops"], 0)


class TestGroupingAndDedupe(unittest.TestCase):
    def test_same_kill_logged_twice_is_one_stop(self) -> None:
        rep, _, _ = _report(kernel_kill(0, 50, "firefox") + "\n" + kernel_kill(1, 50, "firefox"))
        self.assertEqual(rep["stops"], 1)

    def test_two_kills_of_same_program_with_other_pids_stay_two(self) -> None:
        rep, _, _ = _report(kernel_kill(0, 50, "firefox") + "\n" + kernel_kill(30, 51, "firefox"))
        self.assertEqual(rep["stops"], 2)
        self.assertEqual(_groups(rep)[0]["count"], 2)

    def test_kernel_and_oomd_same_app_same_moment(self) -> None:
        text = "\n".join(
            [
                jline(
                    0,
                    "Killed /user.slice/user-4242.slice/user@4242.service/app.slice/"
                    "app-flatpak-org.mozilla.firefox-3120.scope due to memory pressure for "
                    "/user.slice/user-4242.slice "
                    "being 60.00% > 50.00% for > 20s with reclaim activity",
                    _COMM="systemd-oomd",
                ),
                kernel_kill(2, 50, "firefox"),
            ]
        )
        rep, _, _ = _report(text)
        self.assertEqual(rep["stops"], 1)
        self.assertEqual(_groups(rep)[0]["reason"], "why_oomd_pressure")

    def test_unknown_programs_are_not_merged_across_sources(self) -> None:
        text = "\n".join(
            [
                kernel_kill(0, 50, "canaryproc"),
                jline(
                    5,
                    "Killed /user.slice/user-4242.slice/user@4242.service/app.slice/"
                    "app-flatpak-org.example.canaryapp-1.scope due to memory pressure for "
                    "/user.slice/user-4242.slice being 60.00% > 50.00% for > 20s",
                    _COMM="systemd-oomd",
                ),
            ]
        )
        rep, _, _ = _report(text)
        self.assertEqual(rep["stops"], 2)

    def test_out_of_order_timestamps_are_sorted(self) -> None:
        text = "\n".join(
            [
                kernel_kill(3000, 60, "vlc"),
                kernel_kill(0, 50, "firefox"),
                kernel_kill(100, 55, "chromium"),
            ]
        )
        rep, _, _ = _report(text)
        self.assertEqual(len(rep["windows"]), 2)
        self.assertEqual([g["name"] for g in rep["windows"][0]["groups"]], ["Firefox", "Chromium"])
        self.assertEqual([g["name"] for g in rep["windows"][1]["groups"]], ["VLC"])

    def test_time_windows_split_after_five_minutes(self) -> None:
        text = "\n".join([kernel_kill(0, 1, "firefox"), kernel_kill(299, 2, "vlc")])
        rep, _, _ = _report(text)
        self.assertEqual(len(rep["windows"]), 1)
        text = "\n".join([kernel_kill(0, 1, "firefox"), kernel_kill(301, 2, "vlc")])
        rep, _, _ = _report(text)
        self.assertEqual(len(rep["windows"]), 2)

    def test_mixed_time_formats_keep_file_order(self) -> None:
        text = "\n".join(
            [
                "Dec 29 13:00:00 canaryhost kernel: Out of memory: Killed process 1 (vlc) "
                "total-vm:1kB, UID:4242",
                kernel_kill(0, 2, "firefox"),
            ]
        )
        rep, _, _ = _report(text)
        self.assertEqual(len(rep["windows"]), 2)
        self.assertEqual(rep["windows"][0]["groups"][0]["name"], "VLC")


class TestPrivacy(TempDirCase):
    def assert_clean(self, *outputs: str) -> None:
        for out in outputs:
            for canary in CANARIES:
                self.assertNotIn(canary, out, f"canary {canary!r} leaked")

    def test_privacy_fixture_text_and_json_all_languages(self) -> None:
        data = (FIXTURES / "privacy.jsonl").read_bytes()
        for lang in oomr.SUPPORTED_LANGS:
            path = FIXTURES / "privacy.jsonl"
            _, out, err = _run_cli(["--enable", "--lang", lang, str(path)])
            _, js, err2 = _run_cli(["--enable", "--json", "--lang", lang, str(path)])
            self.assert_clean(out, err, js, err2)
            json.loads(js)
        rep, _, _ = _report(data)
        self.assertEqual(rep["stops"], 5)

    def test_control_and_bidi_chars_in_comm_are_not_shown(self) -> None:
        text = "\n".join(
            [
                kernel_kill(0, 1, "fire\u202efox"),
                kernel_kill(1, 2, "canary\x1b[31mproc"),
                kernel_kill(2, 3, "\u0007firefox"),
            ]
        )
        _, out, js = _report(text)
        for bad in ("\u202e", "\x1b", "\x07", "[31m", "canary"):
            self.assertNotIn(bad, out)
            self.assertNotIn(bad, js)
        self.assertNotIn("Firefox", out)

    def test_error_messages_do_not_leak_paths(self) -> None:
        d = self.tmp / "canaryuser"
        d.mkdir()
        link = d / "journal.log"
        target = self.write("target.log", "x")
        link.symlink_to(target)
        for args in ([str(link)], [str(d)], [str(d / "missing-canaryuser")]):
            code, out, err = _run_cli(["--enable", *args])
            self.assertEqual(code, 2)
            self.assert_clean(out, err)

    def test_nul_byte_rejected(self) -> None:
        path = self.write("nul.log", b"Dec 29 12:00:00 h kernel: x\x00y\n")
        code, out, err = _run_cli(["--enable", str(path)])
        self.assertEqual(code, 2)
        self.assertIn("NUL", err)
        self.assertEqual(out, "")


class TestHostileInputs(TempDirCase):
    def test_empty_input(self) -> None:
        code, out, _ = _run_cli(["--enable"], stdin=b"")
        self.assertEqual(code, 0)
        self.assertIn("No program was stopped", out)

    def test_malformed_json_is_counted_not_fatal(self) -> None:
        text = "\n".join(
            [
                '{"MESSAGE": "Out of memory: Killed process 1 (firefox)", ',
                "[1, 2, 3]",
                "{" + '"a":{' * 40 + "1" + "}" * 40,
                kernel_kill(0, 5, "firefox"),
            ]
        )
        rep, out, js = _report(text)
        self.assertEqual(rep["stops"], 1)
        self.assertEqual(rep["_stats"].malformed, 2)
        self.assertIn("could not be read as journal JSON: 2", out)
        self.assertEqual(json.loads(js)["input"]["malformed"], 2)

    def test_invalid_utf8_replaced(self) -> None:
        data = kernel_kill(0, 5, "firefox").encode("utf-8") + b"\n\xff\xfe\n"
        rep, out, _ = _report(data)
        self.assertEqual(rep["stops"], 1)
        self.assertIn("Invalid UTF-8", out)

    def test_oversized_file_rejected(self) -> None:
        path = self.write("big.log", b"a" * 1024)
        with mock.patch.object(oomr, "MAX_FILE_BYTES", 512):
            code, out, err = _run_cli(["--enable", str(path)])
        self.assertEqual(code, 2)
        self.assertIn("maximum size", err)
        self.assertEqual(out, "")

    def test_too_many_lines_rejected(self) -> None:
        path = self.write("many.log", "x\n" * 20)
        with mock.patch.object(oomr, "MAX_LINES", 10):
            code, _, err = _run_cli(["--enable", str(path)])
        self.assertEqual(code, 2)
        self.assertIn("line count", err)

    def test_very_long_line_is_truncated(self) -> None:
        path = self.write("long.log", kernel_kill(0, 5, "firefox") + "\n" + "b" * 20000 + "\n")
        code, out, _ = _run_cli(["--enable", str(path)])
        self.assertEqual(code, 1)
        self.assertIn("Very long lines were shortened", out)

    def test_extreme_counts_are_capped(self) -> None:
        lines = [kernel_kill(i * 0.001, 1000 + i, "firefox") for i in range(300)]
        with mock.patch.object(oomr, "MAX_EVENTS", 100):
            rep, out, _ = _report("\n".join(lines))
        self.assertEqual(rep["stops"], 300)
        self.assertIn("further stops: 200", out)

    def test_fifo_rejected_without_blocking(self) -> None:
        fifo = self.tmp / "fifo"
        os.mkfifo(fifo)
        code, _, err = _run_cli(["--enable", str(fifo)])
        self.assertEqual(code, 2)
        self.assertIn("not a regular file", err)

    def test_json_output_is_valid_and_ascii(self) -> None:
        code, out, _ = _run_cli(
            ["--enable", "--json", "--lang", "uk", str(FIXTURES / "mixed.jsonl")]
        )
        self.assertEqual(code, 1)
        self.assertTrue(out.isascii())
        doc = json.loads(out)
        self.assertEqual(doc["lang"], "uk")
        self.assertEqual(doc["stops"], 4)


if __name__ == "__main__":
    unittest.main()
