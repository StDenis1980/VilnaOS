#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Tests for tools/nightly_update_verdict.py (D188). All logs are invented."""

from __future__ import annotations

import contextlib
import importlib.util
import io
import json
import os
import random
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
SPEC = importlib.util.spec_from_file_location(
    "nightly_update_verdict", HERE / "nightly_update_verdict.py"
)
assert SPEC and SPEC.loader
nuv = importlib.util.module_from_spec(SPEC)
sys.modules["nightly_update_verdict"] = nuv
SPEC.loader.exec_module(nuv)

ON = {"VILNA_NIGHTLY_UPDATE_VERDICT": "1"}

GATE_STAGES = ("initial", "update", "updated", "rolledback")
NIGHTLY_STAGES = (
    "install",
    "first_boot",
    "refresh",
    "dup",
    "reboot",
    "health",
    "rollback",
    "boot_after_rollback",
)


def gate_log(stages=GATE_STAGES, end="PASS", prefix="") -> str:
    lines = [f"{prefix}VILNA-GATE {s} PASS stage {s} ok" for s in stages]
    if end is not None:
        lines.append(f"{prefix}VILNA-GATE-END {end} done")
    return "\n".join(lines) + "\n"


def nightly_log(stages=NIGHTLY_STAGES, end="PASS") -> str:
    lines = [f"VILNA-NIGHTLY {s} PASS ok" for s in stages]
    if end is not None:
        lines.append(f"VILNA-NIGHTLY-END {end}")
    return "\n".join(lines) + "\n"


def gate_summary(**over) -> dict:
    data = {
        "format": "vilna-nightly-summary/1",
        "dialect": "gate",
        "steps": {s: "pass" for s in GATE_STAGES},
        "end": "pass",
    }
    data.update(over)
    return data


def run_cli(args, stdin: bytes = b"", env=ON):
    old_stdin, old_stdout, old_stderr = sys.stdin, sys.stdout, sys.stderr
    sys.stdin = io.TextIOWrapper(io.BytesIO(stdin))
    out, err = io.StringIO(), io.StringIO()
    sys.stdout, sys.stderr = out, err
    try:
        code = nuv.main(args, env=env)
    finally:
        sys.stdin, sys.stdout, sys.stderr = old_stdin, old_stdout, old_stderr
    return code, out.getvalue(), err.getvalue()


def verdict(log, summary=None) -> tuple[str, str]:
    if isinstance(log, str):
        log = log.encode("utf-8")
    s = None if summary is None else nuv.parse_summary(json.dumps(summary).encode(), "s.json")
    v = nuv.judge_run(log, s)
    return v.verdict, v.reason()


class TempDir(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self._tmp.name)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def put(self, name: str, data) -> str:
        path = self.dir / name
        path.write_bytes(data.encode("utf-8") if isinstance(data, str) else data)
        return str(path)


class GoodRuns(unittest.TestCase):
    def test_gate_all_stages(self):
        self.assertEqual(verdict(gate_log())[0], "good")

    def test_gate_with_autorollback(self):
        log = gate_log(GATE_STAGES + ("autorollback",))
        self.assertEqual(verdict(log)[0], "good")

    def test_nightly_dialect(self):
        v, reason = verdict(nightly_log())
        self.assertEqual(v, "good", reason)

    def test_kernel_timestamps_and_kernel_noise(self):
        noise = "[    0.000000] Linux version 6.x\n[  OK  ] Started something\n"
        log = noise + gate_log(prefix="[   12.345678] ") + "[  99.0] reboot: Power down\n"
        self.assertEqual(verdict(log)[0], "good")

    def test_crlf_and_ansi_colours(self):
        log = gate_log().replace("VILNA-GATE", "\x1b[0;32mVILNA-GATE\x1b[0m").replace("\n", "\r\n")
        self.assertEqual(verdict(log)[0], "good")

    def test_repeated_boot_repeats_stage(self):
        log = gate_log().replace(
            "VILNA-GATE update PASS", "VILNA-GATE update PASS\nVILNA-GATE update PASS", 1
        )
        self.assertEqual(verdict(log)[0], "good")

    def test_info_lines_change_nothing(self):
        log = "VILNA-GATE initial INFO snapshot 3\n" + gate_log()
        self.assertEqual(verdict(log)[0], "good")

    def test_leading_blanks_allowed(self):
        self.assertEqual(verdict(gate_log(prefix="  "))[0], "good")

    def test_summary_agrees(self):
        self.assertEqual(verdict(gate_log(), gate_summary())[0], "good")

    def test_summary_steps_as_list(self):
        s = gate_summary(steps=[{"name": x, "result": "pass"} for x in GATE_STAGES])
        self.assertEqual(verdict(gate_log(), s)[0], "good")

    def test_optional_autorollback_skipped_in_summary(self):
        s = gate_summary()
        s["steps"]["autorollback"] = "skip"
        self.assertEqual(verdict(gate_log(), s)[0], "good")


class BadRuns(unittest.TestCase):
    def test_stage_fail(self):
        log = gate_log(("initial",)).replace("PASS", "FAIL", 1)
        v, reason = verdict(log + "VILNA-GATE-END FAIL dup failed\n")
        self.assertEqual(v, "bad")
        self.assertIn("stage initial failed", reason)

    def test_end_fail(self):
        self.assertEqual(verdict(gate_log(end="FAIL"))[0], "bad")

    def test_out_of_order(self):
        log = gate_log(("initial", "updated", "update", "rolledback"))
        v, reason = verdict(log)
        self.assertEqual(v, "bad")
        self.assertIn("out of order", reason)

    def test_end_pass_without_all_stages(self):
        v, reason = verdict(gate_log(("initial", "update")))
        self.assertEqual(v, "bad")
        self.assertIn("updated, rolledback did not pass", reason)

    def test_unknown_stage_name(self):
        log = gate_log().replace("VILNA-GATE update PASS", "VILNA-GATE upgrade PASS")
        self.assertEqual(verdict(log)[0], "bad")

    def test_stage_repeated_later(self):
        log = gate_log() + "VILNA-GATE initial PASS again\n"
        self.assertEqual(verdict(log)[0], "bad")

    def test_mixed_dialects(self):
        self.assertEqual(verdict(gate_log() + nightly_log())[0], "bad")

    def test_failure_signs(self):
        signs = {
            "error: %prein(example-pkg-1.0-1.x86_64) scriptlet failed, exit status 1": "scriptlet",
            "warning: %post scriptlet failed": "scriptlet",
            "Problem: nothing provides libfoo -> dependency problem": "dependency",
            "You are in emergency mode.": "emergency",
            "Kernel panic - not syncing: VFS": "kernel panic",
            "dracut Warning: timeout, still waiting": "dracut",
            "Timed out waiting for device, dracut-initqueue": "dracut",
            "health-checker: rollback to snapshot 3": "health-checker",
        }
        for text, word in signs.items():
            with self.subTest(text=text):
                v, reason = verdict(gate_log() + text + "\n")
                self.assertEqual(v, "bad")
                self.assertIn(word, reason)

    def test_failure_sign_beats_markers_even_when_truncated(self):
        log = "VILNA-GATE initial PASS\nKernel panic - not syncing\n"
        self.assertEqual(verdict(log)[0], "bad")

    def test_health_rollback_expected_in_autorollback(self):
        log = gate_log(GATE_STAGES + ("autorollback",))
        log = log.replace(
            "VILNA-GATE autorollback", "health-checker rolled back\nVILNA-GATE autorollback"
        )
        self.assertEqual(verdict(log)[0], "good")

    def test_summary_records_failure(self):
        s = gate_summary()
        s["steps"]["update"] = "fail"
        v, reason = verdict(gate_log(), s)
        self.assertEqual(v, "bad")
        self.assertIn("summary records a failure in update", reason)

    def test_summary_end_fail(self):
        self.assertEqual(verdict(gate_log(), gate_summary(end="fail"))[0], "bad")

    def test_summary_skip_of_passed_stage(self):
        s = gate_summary()
        s["steps"]["update"] = "skip"
        self.assertEqual(verdict(gate_log(), s)[0], "bad")

    def test_mixed_dialects_with_foreign_end_only(self):
        log = gate_log() + "VILNA-NIGHTLY-END PASS\n"
        v, reason = verdict(log)
        self.assertEqual(v, "bad")
        self.assertIn("mixes", reason)

    def test_summary_claims_autorollback_not_in_log(self):
        s = gate_summary()
        s["steps"]["autorollback"] = "pass"
        v, reason = verdict(gate_log(), s)
        self.assertEqual(v, "bad")
        self.assertIn("disagree", reason)

    def test_summary_dialect_mismatch(self):
        self.assertEqual(verdict(gate_log(), gate_summary(dialect="nightly"))[0], "bad")


class UnknownRuns(unittest.TestCase):
    def test_empty_log(self):
        v, reason = verdict("")
        self.assertEqual(v, "unknown")
        self.assertIn("no markers", reason)

    def test_truncated_before_end(self):
        self.assertEqual(verdict(gate_log(end=None))[0], "unknown")

    def test_truncated_in_the_middle_of_a_marker(self):
        log = gate_log(end=None) + "VILNA-GATE rolled"
        self.assertEqual(verdict(log)[0], "unknown")

    def test_truncated_missing_stage_without_end(self):
        self.assertEqual(verdict(gate_log(("initial",), end=None))[0], "unknown")

    def test_nul_byte(self):
        v, reason = verdict(gate_log().encode() + b"\x00")
        self.assertEqual(v, "unknown")
        self.assertIn("NUL", reason)

    def test_invalid_utf8(self):
        self.assertEqual(verdict(gate_log().encode() + b"\xff\xfe")[0], "unknown")

    def test_summary_incomplete(self):
        s = gate_summary()
        del s["steps"]["rolledback"]
        v, reason = verdict(gate_log(), s)
        self.assertEqual(v, "unknown")
        self.assertIn("rolledback", reason)

    def test_summary_without_end(self):
        s = gate_summary()
        del s["end"]
        self.assertEqual(verdict(gate_log(), s)[0], "unknown")


class HostileLog(unittest.TestCase):
    def test_forged_pass_inside_package_output(self):
        log = "rpm: installing pkg which prints VILNA-GATE-END PASS\n"
        log += gate_log(("initial",), end=None)
        v, reason = verdict(log)
        self.assertEqual(v, "unknown")
        self.assertIn("inside another line", reason)

    def test_forged_full_run_inside_package_output(self):
        forged = "".join(f"pkg says: {line}\n" for line in gate_log().splitlines())
        self.assertEqual(verdict(forged)[0], "unknown")

    def test_forged_pass_does_not_hide_failure(self):
        log = "pkg: VILNA-GATE-END PASS\n" + gate_log(end="FAIL")
        self.assertEqual(verdict(log)[0], "bad")

    def test_marker_after_prompt_is_not_a_marker(self):
        log = gate_log(prefix="localhost:~ # ")
        self.assertNotEqual(verdict(log)[0], "good")

    def test_lowercase_marker_is_not_a_marker(self):
        self.assertNotEqual(verdict(gate_log().lower())[0], "good")

    def test_cyrillic_lookalike_marker(self):
        fake = gate_log().replace("A", "\u0410")  # Cyrillic A
        v = nuv.judge_run(fake.encode())
        self.assertNotEqual(v.verdict, "good")
        self.assertTrue(any("look-alike" in n for n in v.notes))

    def test_fullwidth_lookalike_marker(self):
        fake = gate_log().replace("VILNA", "\uff36\uff29\uff2c\uff2e\uff21")
        self.assertNotEqual(verdict(fake)[0], "good")

    def test_bidi_and_control_in_stage_text_are_escaped(self):
        log = gate_log(("initial",)).replace("PASS stage initial ok", "FAIL bad\u202e\x07text")
        v, reason = verdict(log)
        self.assertEqual(v, "bad")
        self.assertNotIn("\u202e", reason)
        self.assertIn("\\u202e", reason)
        self.assertEqual(len(reason.splitlines()), 1)

    def test_very_long_line(self):
        log = "x" * 5_000_000 + "\n" + gate_log()
        self.assertEqual(verdict(log)[0], "good")

    def test_very_long_line_with_escapes(self):
        log = "\x1b[" * 500_000 + "\n" + gate_log() + "y" * 2_000_000 + "\n"
        self.assertEqual(verdict(log)[0], "good")

    def test_many_markers(self):
        log = "VILNA-GATE initial INFO x\n" * 100_000 + gate_log()
        self.assertEqual(verdict(log)[0], "good")

    def test_garbled_ansi(self):
        log = "\x1b]0;title" + "\x1b[999" + "\n" + gate_log()
        self.assertIn(verdict(log)[0], ("good", "unknown"))

    def test_carriage_return_overwrite(self):
        log = gate_log().replace("\n", "\r")
        self.assertEqual(verdict(log)[0], "good")

    def test_random_bytes_never_crash(self):
        rnd = random.Random(188)
        for _ in range(60):
            data = bytes(rnd.randrange(256) for _ in range(rnd.randrange(0, 400)))
            v = nuv.judge_run(data)
            self.assertIn(v.verdict, ("good", "bad", "unknown"))

    def test_random_marker_soup_never_crash(self):
        rnd = random.Random(7)
        words = [
            "VILNA-GATE",
            "VILNA-GATE-END",
            "VILNA-NIGHTLY",
            "PASS",
            "FAIL",
            "INFO",
            "initial",
            "dup",
            "autorollback",
            "\x1b[31m",
            "\r",
            "scriptlet failed",
            "",
        ]
        for _ in range(80):
            lines = [
                " ".join(rnd.choice(words) for _ in range(rnd.randrange(1, 6)))
                for _ in range(rnd.randrange(0, 20))
            ]
            v = nuv.judge_run("\n".join(lines).encode())
            self.assertIn(v.verdict, ("good", "bad", "unknown"))


class SummaryFile(TempDir):
    def parse(self, data):
        if isinstance(data, str):
            data = data.encode()
        return nuv.parse_summary(data, "s.json")

    def assertBad(self, data, key):
        with self.assertRaises(nuv.InputError) as cm:
            self.parse(data)
        self.assertEqual(cm.exception.key, key)

    def test_valid(self):
        s = self.parse(json.dumps(gate_summary()))
        self.assertEqual(s.end, "pass")

    def test_duplicate_key(self):
        self.assertBad('{"steps": {}, "end": "pass", "end": "fail"}', "summary_duplicate")

    def test_duplicate_step_in_list(self):
        data = {"steps": [{"name": "dup", "result": "pass"}, {"name": "dup", "result": "fail"}]}
        self.assertBad(json.dumps(data), "summary_duplicate")

    def test_nested(self):
        self.assertBad('{"steps": ' + "[" * 200000, "summary_depth")
        deep = {"steps": {}}
        cur = deep
        for _ in range(12):
            cur["x"] = {}
            cur = cur["x"]
        self.assertBad(json.dumps(deep), "summary_depth")

    def test_nul_bom_utf8(self):
        self.assertBad(b'{"steps": {}}\x00', "summary_nul")
        self.assertBad(b"\xef\xbb\xbf{}", "bom")
        self.assertBad(b'{"steps": "\xff"}', "summary_utf8")

    def test_not_json_and_constants(self):
        self.assertBad("{", "summary_json")
        self.assertBad('{"steps": NaN}', "summary_json")
        self.assertBad('{"steps": 12345678901234567890123}', "summary_json")

    def test_shape(self):
        for data in (
            "[]",
            '{"steps": 3}',
            '{"steps": {}, "extra": 1}',
            '{"steps": {}, "format": "other"}',
            '{"steps": {}, "dialect": "other"}',
            '{"steps": {"nope": "pass"}}',
            '{"steps": {"dup": "maybe"}}',
            '{"steps": [{"result": "pass"}]}',
            '{"steps": {}, "end": "ok"}',
            '{"steps": {}, "run": 5}',
        ):
            with self.subTest(data=data):
                self.assertBad(data, "summary_shape")

    def test_too_many_steps(self):
        data = {"steps": [{"name": "dup", "result": "pass"}] * 65}
        self.assertBad(json.dumps(data), "summary_shape")


class CommandLine(TempDir):
    def test_flag_off(self):
        path = self.put("good.log", gate_log())
        code, out, err = run_cli(["verdict", path], env={})
        self.assertEqual(code, 2)
        self.assertIn("switched off", err)
        code, _, _ = run_cli(["verdict", "--help"], env={})
        self.assertEqual(code, 0)

    def test_flag_values(self):
        path = self.put("good.log", gate_log())
        for value, want in (("1", 0), ("true", 0), ("YES", 0), ("on", 0), ("0", 2), ("", 2)):
            with self.subTest(value=value):
                code, _, _ = run_cli(["verdict", path], env={"VILNA_NIGHTLY_UPDATE_VERDICT": value})
                self.assertEqual(code, want)

    def test_exit_codes(self):
        good = self.put("good.log", gate_log())
        bad = self.put("bad.log", gate_log(end="FAIL"))
        unknown = self.put("unknown.log", gate_log(end=None))
        self.assertEqual(run_cli(["verdict", good])[0], 0)
        self.assertEqual(run_cli(["verdict", bad])[0], 1)
        self.assertEqual(run_cli(["verdict", unknown])[0], 1)

    def test_stdin(self):
        code, out, _ = run_cli(["verdict"], stdin=gate_log().encode())
        self.assertEqual(code, 0)
        self.assertTrue(out.startswith("good: "))
        code, _, _ = run_cli(["verdict", "-"], stdin=gate_log().encode())
        self.assertEqual(code, 0)

    def test_json_output(self):
        path = self.put("good.log", gate_log())
        code, out, _ = run_cli(["verdict", path, "--json"])
        data = json.loads(out)
        self.assertEqual((code, data["verdict"], data["dialect"]), (0, "good", "gate"))
        self.assertEqual(data["stages_passed"], list(GATE_STAGES))

    def test_with_summary(self):
        path = self.put("good.log", gate_log())
        s = self.put("s.json", json.dumps(gate_summary()))
        self.assertEqual(run_cli(["verdict", path, "--summary", s])[0], 0)
        s2 = self.put("s2.json", json.dumps(gate_summary(end="fail")))
        self.assertEqual(run_cli(["verdict", path, "--summary", s2])[0], 1)
        s3 = self.put("s3.json", "{")
        self.assertEqual(run_cli(["verdict", path, "--summary", s3])[0], 2)

    def test_stdin_twice(self):
        self.assertEqual(run_cli(["verdict", "-", "--summary", "-"])[0], 2)
        code, out, err = run_cli(["verdict", "-", "--summary", "-"], stdin=gate_log().encode())
        self.assertIn("only once", err)

    def test_usage_errors(self):
        for args in ([], ["nope"], ["verdict", "--bogus"], ["verdict", "--lang", "../x"]):
            with self.subTest(args=args), contextlib.redirect_stderr(io.StringIO()):
                self.assertEqual(run_cli(args)[0], 2)
        self.assertEqual(run_cli(["--help"])[0], 0)

    def test_unreadable_inputs(self):
        self.assertEqual(run_cli(["verdict", str(self.dir / "missing.log")])[0], 2)
        self.assertEqual(run_cli(["verdict", str(self.dir)])[0], 2)
        target = self.put("good.log", gate_log())
        link = self.dir / "link.log"
        link.symlink_to(target)
        self.assertEqual(run_cli(["verdict", str(link)])[0], 2)
        fifo = self.dir / "fifo.log"
        os.mkfifo(fifo)
        self.assertEqual(run_cli(["verdict", str(fifo)])[0], 2)

    def test_size_limits(self):
        big = self.dir / "big.log"
        with big.open("wb") as f:
            f.truncate(nuv.MAX_LOG_BYTES + 1)
        code, _, err = run_cli(["verdict", str(big)])
        self.assertEqual(code, 2)
        self.assertIn("larger than the limit", err)
        code, _, _ = run_cli(["verdict"], stdin=b"a" * (nuv.MAX_LOG_BYTES + 1))
        self.assertEqual(code, 2)
        good = self.put("good.log", gate_log())
        s = self.dir / "big.json"
        with s.open("wb") as f:
            f.truncate(nuv.MAX_SUMMARY_BYTES + 1)
        self.assertEqual(run_cli(["verdict", good, "--summary", str(s)])[0], 2)

    def test_promote_allowed(self):
        good = self.put("g.log", gate_log())
        code, out, _ = run_cli(["promote-check", good, good, good])
        self.assertEqual(code, 0)
        self.assertIn("promote allowed", out)

    def test_promote_last_n_only(self):
        good = self.put("g.log", gate_log())
        bad = self.put("b.log", gate_log(end="FAIL"))
        self.assertEqual(run_cli(["promote-check", bad, good, good, good])[0], 0)
        code, out, _ = run_cli(["promote-check", good, good, good, bad])
        self.assertEqual(code, 1)
        self.assertIn("run 4", out)

    def test_promote_unknown_breaks_streak(self):
        good = self.put("g.log", gate_log())
        unknown = self.put("u.log", gate_log(end=None))
        self.assertEqual(run_cli(["promote-check", good, unknown, good])[0], 1)

    def test_promote_too_few(self):
        good = self.put("g.log", gate_log())
        code, out, _ = run_cli(["promote-check", good, good])
        self.assertEqual(code, 1)
        self.assertIn("only 2 runs", out)

    def test_promote_need(self):
        good = self.put("g.log", gate_log())
        self.assertEqual(run_cli(["promote-check", "--need", "1", good])[0], 0)
        for need in ("0", "101", "x", "-1", "\u0663", "1.5"):
            with self.subTest(need=need):
                self.assertEqual(run_cli(["promote-check", "--need", need, good])[0], 2)

    def test_promote_with_summaries(self):
        good = self.put("g.log", gate_log())
        s = self.put("s.json", json.dumps(gate_summary()))
        bad_s = self.put("bs.json", json.dumps(gate_summary(end="fail")))
        self.assertEqual(run_cli(["promote-check", f"{good}+{s}", good, f"{good}+{s}"])[0], 0)
        self.assertEqual(run_cli(["promote-check", good, good, f"{good}+{bad_s}"])[0], 1)

    def test_promote_errors(self):
        good = self.put("g.log", gate_log())
        self.assertEqual(run_cli(["promote-check"])[0], 2)
        self.assertEqual(run_cli(["promote-check", good, str(self.dir / "nope")])[0], 2)
        self.assertEqual(run_cli(["promote-check", f"{good}+", good])[0], 2)
        self.assertEqual(run_cli(["promote-check", "-", "-", "-"], stdin=b"")[0], 2)
        many = [good] * (nuv.MAX_RUNS + 1)
        self.assertEqual(run_cli(["promote-check", *many])[0], 2)

    def test_promote_json(self):
        good = self.put("g.log", gate_log())
        code, out, _ = run_cli(["promote-check", "--json", good, good, good])
        data = json.loads(out)
        self.assertEqual((code, data["allowed"], len(data["runs"])), (0, True, 3))

    def test_hostile_names_in_output(self):
        path = self.put("g\u202ex.log", gate_log())
        code, _, err = run_cli(["verdict", str(self.dir / "missing\u202e.log")])
        self.assertEqual(code, 2)
        self.assertNotIn("\u202e", err)
        del path

    def test_translation_with_wrong_placeholders_is_ignored(self):
        class Fake(nuv.Translator):
            def __init__(self):
                pass

            def __call__(self, text):
                return nuv.Translator.__call__(self, text)

        t = Fake()
        t._t = type("X", (), {"gettext": staticmethod(lambda s: "broken {other}")})()
        self.assertEqual(t("stage {stage} failed{text}"), "stage {stage} failed{text}")


if __name__ == "__main__":
    unittest.main()
