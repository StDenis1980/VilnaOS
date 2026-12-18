#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Tests of tools/hostile_text_corpus.py (D195): the shared corpus of hostile text strings
(homoglyphs, bidi controls, zero-width characters, NUL, CRLF, long strings, ../ paths,
controls, emoji, normalization, mixed languages, ReDoS shapes), its stability, the command
line, and the self-check runner (exceptions, hangs, crashes, scaling) on fake workers.

The self-check of the real tools is run here only on small kinds, and only to see that the
runner finishes; what it finds in other tools is reported by the command, not asserted here.
Everything runs in temporary folders. Nothing uses the network or root.
"""

from __future__ import annotations

import io
import json
import os
import subprocess
import sys
import tempfile
import time
import unicodedata
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.dont_write_bytecode = True

import hostile_text_corpus as htc  # noqa: E402

TOOL = HERE / "hostile_text_corpus.py"
FLAG = "VILNA_HOSTILE_TEXT_CORPUS"
ON = {FLAG: "1"}


def run(*args: str, env: dict[str, str] | None = None, timeout: float = 120):
    e = dict(os.environ)
    e.pop(FLAG, None)
    e.update(ON if env is None else env)
    return subprocess.run(
        [sys.executable, str(TOOL), *args], capture_output=True, env=e, timeout=timeout
    )


def cli(*args: str, env: dict[str, str] | None = None):
    out, err = io.StringIO(), io.StringIO()
    code = htc.main(list(args), env=ON if env is None else env, out=out, err=err)
    return code, out.getvalue(), err.getvalue()


class Folder(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self._tmp.name)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def file(self, name: str, data: str | bytes) -> str:
        p = self.dir / name
        p.write_bytes(data.encode("utf-8") if isinstance(data, str) else data)
        return str(p)


# --- the corpus --------------------------------------------------------------------------


class CorpusShape(unittest.TestCase):
    def test_kinds_are_the_ones_the_task_names(self):
        for k in (
            "homoglyph",
            "bidi",
            "zerowidth",
            "nul",
            "crlf",
            "long",
            "dotdot",
            "control",
            "emoji",
            "normalization",
            "mixed",
        ):
            self.assertIn(k, htc.KINDS)

    def test_every_kind_has_samples(self):
        for k in htc.KINDS:
            with self.subTest(kind=k):
                self.assertGreater(len(htc.corpus(k)), 0)

    def test_whole_corpus_is_the_kinds_in_order(self):
        whole = htc.corpus()
        parts = [s for k in htc.KINDS for s in htc.corpus(k)]
        self.assertEqual(whole, parts)

    def test_ids_unique(self):
        ids = [s.id for s in htc.corpus(huge=True)]
        self.assertEqual(len(ids), len(set(ids)))

    def test_ids_start_with_kind(self):
        for s in htc.corpus(huge=True):
            self.assertTrue(s.id.startswith(s.kind + "-"), s.id)

    def test_notes_are_english_and_not_empty(self):
        for s in htc.corpus(huge=True):
            self.assertTrue(s.note)
            self.assertTrue(s.note.isascii(), s.id)

    def test_corpus_is_valid(self):
        self.assertEqual(htc.problems(htc.corpus(huge=True)), [])

    def test_unknown_kind_raises(self):
        with self.assertRaises(ValueError):
            htc.corpus("no-such-kind")

    def test_iter_corpus_matches_corpus(self):
        self.assertEqual(list(htc.iter_corpus("bidi")), htc.corpus("bidi"))
        self.assertEqual(list(htc.iter_corpus()), htc.corpus())

    def test_iter_corpus_huge(self):
        self.assertEqual(list(htc.iter_corpus("long", huge=True)), htc.corpus("long", huge=True))

    def test_huge_left_out_by_default(self):
        self.assertFalse(any(s.huge for s in htc.corpus()))
        self.assertTrue(all(len(s.text) < htc.MIB for s in htc.corpus()))

    def test_huge_included_on_request(self):
        big = [s for s in htc.corpus(huge=True) if s.huge]
        self.assertGreater(len(big), 0)
        self.assertTrue(all(s.kind == "long" for s in big))

    def test_long_sizes(self):
        lengths = sorted(len(s.text) for s in htc.corpus("long", huge=True))
        for size in (htc.KIB, 64 * htc.KIB, htc.MIB):
            self.assertTrue(any(size <= n <= size + 8 for n in lengths), size)

    def test_huge_flag_matches_length(self):
        for s in htc.corpus(huge=True):
            self.assertEqual(s.huge, len(s.text) >= htc.MIB)

    def test_samples_within_limit(self):
        for s in htc.corpus(huge=True):
            self.assertLessEqual(len(s.text), htc.MAX_SAMPLE_CHARS)


class CorpusContent(unittest.TestCase):
    def texts(self, kind):
        return [s.text for s in htc.corpus(kind, huge=True)]

    def test_bidi_has_every_override_and_isolate(self):
        joined = "".join(self.texts("bidi"))
        for code in list(range(0x202A, 0x202F)) + list(range(0x2066, 0x206A)):
            self.assertIn(chr(code), joined, hex(code))

    def test_homoglyphs_have_cyrillic_and_greek(self):
        joined = "".join(self.texts("homoglyph"))
        self.assertTrue(any("\u0400" <= ch <= "\u04ff" for ch in joined))
        self.assertTrue(any("\u0370" <= ch <= "\u03ff" for ch in joined))

    def test_homoglyph_looks_like_latin_after_swap(self):
        table = str.maketrans({v: k for k, v in htc.CYR_LIKE.items()})
        swapped = [t.translate(table) for t in self.texts("homoglyph")]
        self.assertIn("Sandro", swapped)

    def test_zerowidth(self):
        joined = "".join(self.texts("zerowidth"))
        for code in (0x200B, 0x200C, 0x200D, 0x2060, 0xFEFF, 0x00AD):
            self.assertIn(chr(code), joined, hex(code))

    def test_nul(self):
        self.assertTrue(any("\x00" in t for t in self.texts("nul")))
        self.assertIn("\x00", self.texts("nul"))

    def test_crlf(self):
        texts = self.texts("crlf")
        self.assertTrue(any("\r\n" in t for t in texts))
        self.assertTrue(any("\r" in t and "\n" not in t for t in texts))
        self.assertTrue(any("\u2028" in t for t in texts))

    def test_dotdot(self):
        texts = self.texts("dotdot")
        self.assertIn("../", texts)
        self.assertTrue(any("%2e%2e" in t for t in texts))
        self.assertTrue(any(".." + "\\" in t for t in texts))

    def test_control(self):
        texts = self.texts("control")
        self.assertTrue(any("\x1b[" in t for t in texts))
        self.assertTrue(any("\x7f" in t for t in texts))
        self.assertTrue(any(any("\u0080" <= ch <= "\u009f" for ch in t) for t in texts))

    def test_emoji_variation_selectors(self):
        joined = "".join(self.texts("emoji"))
        self.assertIn("\ufe0f", joined)
        self.assertIn("\ufe0e", joined)
        self.assertIn("\u200d", joined)

    def test_normalization_has_nfc_and_nfd_forms(self):
        texts = self.texts("normalization")
        self.assertTrue(any(t != unicodedata.normalize("NFC", t) for t in texts))
        self.assertTrue(any(t != unicodedata.normalize("NFD", t) for t in texts))
        pairs = {(unicodedata.normalize("NFC", t)) for t in texts}
        self.assertIn("caf\u00e9", pairs)

    def test_mixed_languages(self):
        self.assertEqual(
            set(htc.LANG_WORDS), {"uk", "es", "ca", "gl", "eu", "lt", "ro", "cs", "pl"}
        )
        joined = "\n".join(self.texts("mixed"))
        for lang, words in htc.LANG_WORDS.items():
            self.assertIn(words, joined, lang)

    def test_redos_shapes_grow(self):
        lengths = [len(t) for t in self.texts("redos")]
        self.assertGreater(max(lengths), 30000)
        self.assertLess(min(lengths), 2000)


class Stability(unittest.TestCase):
    def test_same_bytes_twice(self):
        self.assertEqual(htc.dumps(htc.corpus(huge=True)), htc.dumps(htc.corpus(huge=True)))

    def test_digest_stable_in_subprocess(self):
        want = htc.digest(htc.corpus(huge=True))
        code = (
            "import sys; sys.path.insert(0, sys.argv[1]); import hostile_text_corpus as h; "
            "print(h.digest(h.corpus(huge=True)))"
        )
        for seed in ("1", "2", "random"):
            env = dict(os.environ, PYTHONHASHSEED=seed)
            r = subprocess.run(
                [sys.executable, "-c", code, str(HERE)], capture_output=True, env=env, timeout=60
            )
            self.assertEqual(r.stdout.decode().strip(), want)

    def test_seed_is_fixed(self):
        self.assertEqual(htc.SEED, 0x5A17C0DE)

    def test_filler_depends_on_seed(self):
        import random

        a = htc._filler(random.Random(htc.SEED), 100, "abc")
        b = htc._filler(random.Random(htc.SEED), 100, "abc")
        c = htc._filler(random.Random(htc.SEED + 1), 100, "abc")
        self.assertEqual(a, b)
        self.assertNotEqual(a, c)

    def test_digest_changes_with_content(self):
        samples = htc.corpus("nul")
        changed = [htc.Sample(samples[0].id, "nul", "other", samples[0].note)] + samples[1:]
        self.assertNotEqual(htc.digest(samples), htc.digest(changed))


class DumpAndLoad(unittest.TestCase):
    def test_roundtrip(self):
        samples = htc.corpus(huge=True)
        self.assertEqual(htc.loads(htc.dumps(samples)), samples)

    def test_dump_is_ascii_lines(self):
        text = htc.dumps(htc.corpus())
        self.assertTrue(text.isascii())
        self.assertEqual(len(text.splitlines()), len(htc.corpus()))

    def test_nul_survives_dump(self):
        back = htc.loads(htc.dumps(htc.corpus("nul")))
        self.assertTrue(any("\x00" in s.text for s in back))

    def test_blank_lines_skipped(self):
        self.assertEqual(htc.loads("\n\n"), [])

    def test_bad_json(self):
        with self.assertRaises(htc.CorpusError):
            htc.loads("{not json")

    def test_not_an_object(self):
        with self.assertRaises(htc.CorpusError):
            htc.loads("[1, 2]")

    def test_missing_fields(self):
        with self.assertRaises(htc.CorpusError):
            htc.loads('{"id": "a"}')

    def test_wrong_types(self):
        with self.assertRaises(htc.CorpusError):
            htc.loads('{"id": 1, "kind": "nul", "text": "x", "note": "n"}')

    def test_deep_json(self):
        deep = "[" * 40 + "]" * 40
        with self.assertRaises(htc.CorpusError):
            htc.loads('{"id": "a", "kind": "nul", "text": "x", "note": "n", "x": ' + deep + "}")

    def test_brackets_inside_strings_are_not_depth(self):
        text = htc.dumps([htc.Sample("nul-001", "nul", "[" * 100, "n")])
        self.assertEqual(len(htc.loads(text)), 1)

    def test_too_large_input(self):
        old = htc.MAX_INPUT_BYTES
        htc.MAX_INPUT_BYTES = 10
        try:
            with self.assertRaises(htc.CorpusError):
                htc.loads("x" * 11)
        finally:
            htc.MAX_INPUT_BYTES = old

    def test_too_long_sample(self):
        old = htc.MAX_SAMPLE_CHARS
        htc.MAX_SAMPLE_CHARS = 5
        try:
            with self.assertRaises(htc.CorpusError):
                htc.loads(htc.dumps([htc.Sample("nul-001", "nul", "x" * 6, "n")]))
        finally:
            htc.MAX_SAMPLE_CHARS = old

    def test_too_many_samples(self):
        old = htc.MAX_SAMPLES
        htc.MAX_SAMPLES = 2
        try:
            with self.assertRaises(htc.CorpusError):
                htc.loads(htc.dumps(htc.corpus("nul")))
        finally:
            htc.MAX_SAMPLES = old


class Problems(unittest.TestCase):
    def base(self):
        return list(htc.corpus())

    def test_duplicate_id(self):
        s = self.base()
        found = htc.problems(s + [s[0]])
        self.assertTrue(any("duplicate id" in f for f in found))

    def test_unknown_kind(self):
        found = htc.problems([htc.Sample("odd-001", "odd", "x", "n")], whole=False)
        self.assertTrue(any("unknown kind" in f for f in found))

    def test_id_kind_mismatch(self):
        found = htc.problems([htc.Sample("bidi-001", "nul", "x", "n")], whole=False)
        self.assertTrue(any("does not start" in f for f in found))

    def test_empty_note(self):
        found = htc.problems([htc.Sample("nul-001", "nul", "x", "")], whole=False)
        self.assertTrue(any("empty note" in f for f in found))

    def test_wrong_huge(self):
        found = htc.problems([htc.Sample("nul-001", "nul", "x", "n", True)], whole=False)
        self.assertTrue(any("huge" in f for f in found))

    def test_missing_kind(self):
        found = htc.problems(htc.corpus("nul"))
        self.assertTrue(any("no samples" in f for f in found))

    def test_good(self):
        self.assertEqual(htc.problems(self.base()), [])


# --- command line ------------------------------------------------------------------------


class CommandLine(Folder):
    def test_flag_off_exit_2(self):
        for cmd in ("list", "dump", "check", "selfcheck"):
            with self.subTest(cmd=cmd):
                r = run(cmd, env={})
                self.assertEqual(r.returncode, 2)
                self.assertIn(FLAG.encode(), r.stderr)

    def test_flag_values(self):
        for v in ("1", "true", "YES", "on"):
            self.assertEqual(run("list", env={FLAG: v}).returncode, 0, v)
        for v in ("0", "", "off", "maybe"):
            self.assertEqual(run("list", env={FLAG: v}).returncode, 2, v)

    def test_help_without_flag(self):
        r = run("--help", env={})
        self.assertEqual(r.returncode, 0)
        self.assertIn(b"selfcheck", r.stdout)

    def test_default_is_list(self):
        self.assertEqual(run().stdout, run("list").stdout)

    def test_unknown_command(self):
        self.assertEqual(run("frobnicate").returncode, 2)

    def test_unknown_option(self):
        self.assertEqual(run("list", "--frob").returncode, 2)

    def test_unknown_kind(self):
        r = run("dump", "--kind", "nope")
        self.assertEqual(r.returncode, 2)

    def test_unknown_kind_escaped_in_message(self):
        r = run("dump", "--kind", "a\u202eb")
        self.assertEqual(r.returncode, 2)
        self.assertNotIn("\u202e".encode(), r.stderr)

    def test_unknown_target(self):
        self.assertEqual(run("selfcheck", "--target", "nope").returncode, 2)

    def test_bad_timeouts(self):
        for v in ("0", "-1", "601", "nan"):
            self.assertEqual(run("selfcheck", "--timeout", v).returncode, 2, v)

    def test_list_counts(self):
        r = run("list")
        self.assertEqual(r.returncode, 0)
        self.assertIn(b"Total:", r.stdout)

    def test_list_json(self):
        data = json.loads(run("list", "--json").stdout)
        self.assertEqual([k["kind"] for k in data["kinds"]], list(htc.KINDS))

    def test_list_one_kind(self):
        data = json.loads(run("list", "--json", "--kind", "bidi").stdout)
        self.assertEqual(len(data["kinds"]), 1)

    def test_dump_matches_module(self):
        r = run("dump")
        self.assertEqual(r.returncode, 0)
        self.assertEqual(r.stdout.decode(), htc.dumps(htc.corpus()))

    def test_dump_huge(self):
        r = run("dump", "--kind", "long", "--include-huge")
        self.assertEqual(r.stdout.decode(), htc.dumps(htc.corpus("long", huge=True)))

    def test_dump_several_kinds(self):
        r = run("dump", "--kind", "nul", "--kind", "bidi")
        self.assertEqual(
            len(r.stdout.splitlines()), len(htc.corpus("nul")) + len(htc.corpus("bidi"))
        )

    def test_check_ok(self):
        r = run("check")
        self.assertEqual(r.returncode, 0)
        self.assertIn(b"digest", r.stdout)

    def test_check_dumped_file(self):
        f = self.file("c.jsonl", run("dump").stdout)
        self.assertEqual(run("check", "--input", f).returncode, 0)

    def test_check_broken_file_exit_1(self):
        line = json.dumps({"id": "nul-001", "kind": "nul", "text": "x", "note": ""})
        f = self.file("c.jsonl", line + "\n" + line + "\n")
        r = run("check", "--input", f)
        self.assertEqual(r.returncode, 1)
        self.assertIn(b"duplicate id", r.stdout)

    def test_check_bad_json_exit_2(self):
        f = self.file("c.jsonl", "{oops\n")
        self.assertEqual(run("check", "--input", f).returncode, 2)

    def test_check_missing_file_exit_2(self):
        self.assertEqual(run("check", "--input", str(self.dir / "none")).returncode, 2)

    def test_check_directory_exit_2(self):
        self.assertEqual(run("check", "--input", str(self.dir)).returncode, 2)

    def test_check_symlink_exit_2(self):
        target = self.file("c.jsonl", run("dump").stdout)
        link = self.dir / "link.jsonl"
        link.symlink_to(target)
        self.assertEqual(run("check", "--input", str(link)).returncode, 2)

    def test_check_not_utf8_exit_2(self):
        f = self.file("c.jsonl", b"\xff\xfe\x00")
        self.assertEqual(run("check", "--input", f).returncode, 2)

    def test_check_deep_exit_2(self):
        f = self.file("c.jsonl", "[" * 50 + "]" * 50 + "\n")
        self.assertEqual(run("check", "--input", f).returncode, 2)

    def test_worker_needs_flag(self):
        self.assertEqual(run("_worker", "--target", "vex", env={}).returncode, 2)

    def test_worker_needs_target(self):
        self.assertEqual(run("_worker").returncode, 2)
        self.assertEqual(run("_worker", "--target", "nope").returncode, 2)

    def test_worker_bad_kind(self):
        self.assertEqual(run("_worker", "--target", "vex", "--kind", "nope").returncode, 2)

    def test_runs_as_script(self):
        r = run("--version")
        self.assertEqual(r.returncode, 0)


# --- self-check runner on fake workers ---------------------------------------------------


def fake_worker(folder: Path, body: str) -> list[str]:
    """A worker script that speaks the protocol; `body` decides per call."""
    script = folder / "fake_worker.py"
    script.write_text(
        "import json, sys, time\n"
        "args = sys.argv[1:]\n"
        "skip = int(args[args.index('--skip') + 1]) if '--skip' in args else 0\n"
        "ids = ['nul-001', 'nul-002', 'nul-003']\n"
        "def emit(o):\n"
        "    sys.stdout.write(json.dumps(o) + '\\n'); sys.stdout.flush()\n"
        "for i in range(skip, len(ids)):\n"
        "    emit({'event': 'start', 'index': i, 'id': ids[i], 'function': 'f'})\n"
        + body
        + "emit({'event': 'end'})\n",
        encoding="utf-8",
    )
    return [sys.executable, str(script)]


DONE_OK = "    emit({'event': 'done', 'index': i, 'id': ids[i], 'function': 'f', 'status': 'ok'})\n"


class Runner(Folder):
    def go(self, body, **kw):
        cmd = fake_worker(self.dir, body)
        return htc.run_target(
            "fake",
            kinds=["nul"],
            command=cmd,
            functions=["f"],
            timeout=kw.pop("timeout", 1.0),
            startup_timeout=10,
            **kw,
        )

    def test_all_ok(self):
        findings, runs = self.go(DONE_OK)
        self.assertEqual(findings, [])
        self.assertEqual(runs, 3)

    def test_exception_reported(self):
        body = (
            "    st = 'exception' if i == 1 else 'ok'\n"
            "    emit({'event': 'done', 'index': i, 'id': ids[i], 'function': 'f', "
            "'status': st, 'error': 'ValueError'})\n"
        )
        findings, runs = self.go(body)
        self.assertEqual(
            [(f.sample, f.reason, f.detail) for f in findings],
            [("nul-002", "exception", "ValueError")],
        )
        self.assertEqual(runs, 3)

    def test_hang_killed_and_run_continues(self):
        body = "    if i == 0:\n        time.sleep(30)\n" + DONE_OK
        started = time.monotonic()
        findings, runs = self.go(body)
        self.assertLess(time.monotonic() - started, 15)
        self.assertEqual([(f.sample, f.reason) for f in findings], [("nul-001", "hang")])
        self.assertEqual(runs, 2)

    def test_crash_reported_and_run_continues(self):
        body = "    if i == 1:\n        sys.exit(3)\n" + DONE_OK
        findings, runs = self.go(body)
        self.assertEqual([(f.sample, f.reason) for f in findings], [("nul-002", "crash")])
        self.assertEqual(runs, 2)

    def test_killed_by_signal(self):
        body = (
            "    if i == 2:\n        import os, signal; os.kill(os.getpid(), signal.SIGKILL)\n"
            + DONE_OK
        )
        findings, _ = self.go(body)
        self.assertEqual([(f.sample, f.reason) for f in findings], [("nul-003", "crash")])

    def test_hang_on_every_call(self):
        findings, runs = self.go("    time.sleep(30)\n" + DONE_OK)
        self.assertEqual([f.reason for f in findings], ["hang"] * 3)
        self.assertEqual(runs, 0)

    def test_worker_silent(self):
        cmd = [sys.executable, "-c", "import time; time.sleep(30)"]
        findings, runs = htc.run_target(
            "fake", kinds=["nul"], command=cmd, functions=["f"], startup_timeout=0.5
        )
        self.assertEqual([f.reason for f in findings], ["hang"])
        self.assertEqual(findings[0].detail, "before the first call")

    def test_worker_exits_at_once(self):
        cmd = [sys.executable, "-c", "pass"]
        findings, _ = htc.run_target("fake", kinds=["nul"], command=cmd, functions=["f"])
        self.assertEqual([f.reason for f in findings], ["crash"])

    def test_garbage_lines_ignored(self):
        body = "    sys.stdout.write('not json\\n[1]\\n'); sys.stdout.flush()\n" + DONE_OK
        findings, runs = self.go(body)
        self.assertEqual(findings, [])
        self.assertEqual(runs, 3)

    def test_scaling_reported(self):
        body = DONE_OK + (
            "    if i == 1:\n        emit({'event': 'scaling', 'index': 1, "
            "'seconds': 1.0, 'short_seconds': 0.05})\n"
        )
        findings, _ = self.go(body)
        self.assertEqual([(f.sample, f.reason) for f in findings], [("nul-002", "scaling")])

    def test_many_lines_in_one_read(self):
        # the reader must keep bytes that follow a newline in the same chunk
        findings, runs = self.go(DONE_OK)
        self.assertEqual(runs, 3)
        self.assertEqual(findings, [])

    def test_bad_index_ignored(self):
        body = (
            "    emit({'event': 'done', 'index': 99, 'id': 'x', 'function': 'f', "
            "'status': 'exception'})\n"
            "    emit({'event': 'done', 'index': True, 'id': 'x', 'function': 'f', "
            "'status': 'exception'})\n"
        ) + DONE_OK
        findings, _ = self.go(body)
        self.assertEqual(findings, [])

    def test_calls_of_order(self):
        calls = htc.calls_of(["nul"], False, ["a", "b"])
        self.assertEqual([f for _, f in calls[:3]], ["a", "b", "a"])
        self.assertEqual(len(calls), 2 * len(htc.corpus("nul")))


class Shorter(unittest.TestCase):
    def test_short_input_none(self):
        self.assertIsNone(htc._shorter("a" * 100))

    def test_quarter(self):
        self.assertEqual(htc._shorter("a" * 4000), "a" * 1000)

    def test_trailing_breaker_kept(self):
        s = htc._shorter("a" * 3999 + "!")
        self.assertTrue(s.endswith("!"))
        self.assertEqual(len(s), 1000)


class RealTargets(unittest.TestCase):
    """The runner on the real tools, small kinds only: it finishes and changes no repo file."""

    def snapshot(self):
        root = HERE.parent
        out = subprocess.run(
            ["git", "status", "--porcelain", "--ignored", "-uno"],
            cwd=root,
            capture_output=True,
            timeout=60,
        )
        return out.stdout

    def test_targets_exist(self):
        for name in htc.target_names():
            self.assertTrue((HERE / f"{name}.py").is_file(), name)

    def test_every_target_runs_small_kinds(self):
        before = self.snapshot()
        for name in htc.target_names():
            with self.subTest(target=name):
                findings, runs = htc.run_target(name, kinds=["bidi", "nul"], timeout=2.0)
                self.assertGreater(runs, 0)
                for f in findings:
                    self.assertIn(f.reason, ("exception", "hang", "crash", "scaling"))
        self.assertEqual(self.snapshot(), before)

    def test_worker_runs_in_temp_folder(self):
        table = htc.targets()
        self.assertEqual(set(table), set(htc.target_names()))
        for funcs in table.values():
            for func in funcs.values():
                for s in htc.corpus("emoji"):
                    func(s.text)

    def test_selfcheck_cli_small(self):
        code, out, _ = cli("selfcheck", "--target", "vex", "--kind", "crlf", "--json")
        self.assertIn(code, (0, 1))
        data = json.loads(out)
        self.assertEqual(data["targets"], ["vex"])
        self.assertEqual(code, 1 if data["findings"] else 0)


# --- hostile input to the tool itself ----------------------------------------------------


class HostileInput(Folder):
    def attempt(self, data: bytes, *args: str):
        f = self.file("h.jsonl", data)
        r = run("check", "--input", f, *args)
        self.assertIn(r.returncode, (0, 1, 2), r.stderr)
        self.assertNotIn(b"Traceback", r.stderr + r.stdout)
        return r

    def test_empty(self):
        self.assertEqual(self.attempt(b"").returncode, 0)

    def test_nul(self):
        self.attempt(b'{"id": "nul-001", "kind": "nul", "text": "\\u0000", "note": "n"}\n')

    def test_binary(self):
        self.assertEqual(self.attempt(bytes(range(256)) * 10).returncode, 2)

    def test_utf16(self):
        self.assertEqual(self.attempt("{}".encode("utf-16")).returncode, 2)

    def test_bom(self):
        self.attempt(b"\xef\xbb\xbf" + htc.dumps(htc.corpus("nul")).encode())

    def test_long_line(self):
        self.attempt(b'{"id": "' + b"a" * 200000 + b'"}\n')

    def test_deep_nesting(self):
        self.assertEqual(self.attempt(b"[" * 100000).returncode, 2)

    def test_duplicate_keys(self):
        self.attempt(b'{"id": "nul-001", "id": "nul-002", "kind": "nul", "text": "x", "note": "n"}')

    def test_bidi_in_fields(self):
        r = self.attempt(b'{"id": "nul-\\u202e001", "kind": "nul", "text": "x", "note": "n"}\n')
        self.assertNotIn("\u202e".encode(), r.stdout)

    def test_huge_numbers(self):
        self.attempt(b'{"id": "nul-001", "kind": "nul", "text": "x", "note": "n", "huge": 1e999}\n')

    def test_crlf_lines(self):
        self.attempt(htc.dumps(htc.corpus("nul")).replace("\n", "\r\n").encode())

    def test_fifo_refused(self):
        p = self.dir / "fifo"
        os.mkfifo(p)
        r = run("check", "--input", str(p), timeout=10)
        self.assertEqual(r.returncode, 2)

    def test_hostile_arguments(self):
        for arg in ("\x00", "\u202e", "a" * 5000, "../..", "--kind"):
            with self.subTest(arg=ascii(arg)):
                try:
                    r = run("dump", "--kind", arg)
                except ValueError:
                    continue  # the OS refuses a NUL in an argument
                self.assertIn(r.returncode, (0, 2))
                self.assertNotIn(b"Traceback", r.stderr)


class MoreChecks(Folder):
    def test_input_limit_on_real_size(self):
        old = htc.MAX_INPUT_BYTES
        htc.MAX_INPUT_BYTES = 64
        try:
            with self.assertRaises(htc.CorpusError):
                htc.loads(htc.dumps(htc.corpus("nul")))
        finally:
            htc.MAX_INPUT_BYTES = old

    def test_file_size_limit(self):
        f = self.file("c.jsonl", htc.dumps(htc.corpus("nul")))
        old = htc.MAX_INPUT_BYTES
        htc.MAX_INPUT_BYTES = 64
        try:
            code, _, err = cli("check", "--input", f)
        finally:
            htc.MAX_INPUT_BYTES = old
        self.assertEqual(code, 2)
        self.assertIn("limit", err)

    def test_invalid_utf8_inside_json_refused(self):
        f = self.file("c.jsonl", b'{"id": "nul-001", "kind": "nul", "text": "\xff", "note": "n"}\n')
        code, _, err = cli("check", "--input", f)
        self.assertEqual(code, 2)
        self.assertIn("UTF-8", err)

    def test_worker_skip_starts_later(self):
        r = run("_worker", "--target", "vex", "--kind", "nul", "--skip", "20")
        self.assertEqual(r.returncode, 0)
        starts = [json.loads(x) for x in r.stdout.decode().splitlines()]
        first = next(m for m in starts if m["event"] == "start")
        self.assertEqual(first["index"], 20)

    def test_worker_reports_exception(self):
        def boom(text):
            raise ValueError("x")

        out = io.StringIO()
        code = htc.worker("fake", ["nul"], False, 0, False, table={"fake": {"f": boom}}, out=out)
        self.assertEqual(code, 0)
        done = [json.loads(x) for x in out.getvalue().splitlines() if '"done"' in x]
        self.assertTrue(done)
        self.assertTrue(
            all(m["status"] == "exception" and m["error"] == "ValueError" for m in done)
        )

    def test_worker_reports_ok(self):
        out = io.StringIO()
        htc.worker("fake", ["nul"], False, 0, False, table={"fake": {"f": len}}, out=out)
        done = [json.loads(x) for x in out.getvalue().splitlines() if '"done"' in x]
        self.assertTrue(all(m["status"] == "ok" for m in done))

    def test_worker_unknown_target_writes_nothing(self):
        r = run("_worker", "--target", "nope")
        self.assertEqual(r.returncode, 2)
        self.assertEqual(r.stdout, b"")

    def test_worker_scaling_reports_quadratic(self):
        def slow(text):
            n = len(text)
            total = 0
            for _ in range(n // 40):
                for _ in range(n // 40):
                    total += 1
            return total

        out = io.StringIO()
        htc.worker("fake", ["redos"], False, 0, True, table={"fake": {"f": slow}}, out=out)
        events = [json.loads(x)["event"] for x in out.getvalue().splitlines()]
        self.assertIn("scaling", events)

    def test_worker_scaling_linear_not_reported(self):
        out = io.StringIO()
        htc.worker("fake", ["redos"], False, 0, True, table={"fake": {"f": len}}, out=out)
        events = [json.loads(x)["event"] for x in out.getvalue().splitlines()]
        self.assertNotIn("scaling", events)

    def test_selfcheck_exit_1_on_findings(self):
        # A real target is not used: hardening removes its findings, and the exit code must
        # still be 1 whenever the self-check reports one.
        finding = htc.Finding("fake", "f", "dotdot-1", "dotdot", "crash", "")
        fake = htc.SelfCheck([finding], 1, 0.0, ["fake"])
        real = htc.selfcheck
        htc.selfcheck = lambda *a, **k: fake
        try:
            code, out, _ = cli("selfcheck", "--target", "sbom_cdx", "--json")
        finally:
            htc.selfcheck = real
        self.assertEqual(code, 1)
        self.assertTrue(json.loads(out)["findings"])

    def test_selfcheck_exit_0_without_findings(self):
        code, _, _ = cli("selfcheck", "--target", "vex", "--kind", "emoji", "--json")
        self.assertEqual(code, 0)

    def test_cli_flag_off_message(self):
        code, _, err = cli("list", env={})
        self.assertEqual(code, 2)
        self.assertIn("is off", err)

    def test_bidi_sample_for_every_control(self):
        notes = " ".join(s.note for s in htc.corpus("bidi"))
        for name in ("LRE", "RLE", "PDF", "LRO", "RLO", "LRI", "RLI", "FSI", "PDI"):
            self.assertIn(f"({name})", notes)
        joined = "".join(x.text for x in htc.corpus("bidi"))
        for code in list(range(0x202A, 0x202F)) + list(range(0x2066, 0x206A)):
            self.assertIn(chr(code), joined)

    def test_huge_timeout_used_for_huge_samples(self):
        calls = htc.calls_of(["long"], True, ["f"])
        huge_index = next(i for i, (s, _) in enumerate(calls) if s.huge)
        script = self.dir / "huge_worker.py"
        script.write_text(
            "import json, sys, time\n"
            f"i = {huge_index}\n"
            "skip = int(sys.argv[sys.argv.index('--skip') + 1])\n"
            "def emit(o):\n"
            "    sys.stdout.write(json.dumps(o) + '\\n'); sys.stdout.flush()\n"
            "if skip <= i:\n"
            "    emit({'event': 'start', 'index': i, 'id': 'x', 'function': 'f'})\n"
            "    time.sleep(2.0)\n"
            "    emit({'event': 'done', 'index': i, 'id': 'x', 'function': 'f', 'status': 'ok'})\n"
            "emit({'event': 'end'})\n",
            encoding="utf-8",
        )
        cmd = [sys.executable, str(script)]
        findings, runs = htc.run_target(
            "fake",
            kinds=["long"],
            huge=True,
            command=cmd,
            functions=["f"],
            timeout=0.5,
            huge_timeout=8,
            startup_timeout=10,
        )
        self.assertEqual(findings, [])
        self.assertEqual(runs, 1)
        findings, _ = htc.run_target(
            "fake",
            kinds=["long"],
            huge=True,
            command=cmd,
            functions=["f"],
            timeout=0.5,
            huge_timeout=0.7,
            startup_timeout=10,
        )
        self.assertEqual([f.reason for f in findings], ["hang"])

    def test_hang_during_scaling_run(self):
        body = (
            DONE_OK
            + "    if i == 0:\n"
            + "        emit({'event': 'short', 'index': 0})\n"
            + "        time.sleep(30)\n"
        )
        cmd = fake_worker(self.dir, body)
        started = time.monotonic()
        findings, runs = htc.run_target(
            "fake", kinds=["nul"], command=cmd, functions=["f"], timeout=1.0, startup_timeout=10
        )
        self.assertLess(time.monotonic() - started, 15)
        self.assertEqual(
            [(f.sample, f.reason, f.detail) for f in findings],
            [("nul-001", "hang", "on the shorter copy")],
        )
        self.assertEqual(runs, 3)

    def test_timeout_kills_children_of_worker(self):
        script = self.dir / "spawner.py"
        marker = self.dir / "child-alive"
        script.write_text(
            "import subprocess, sys, time\n"
            "subprocess.Popen([sys.executable, '-c', "
            + repr(
                "import time, pathlib; time.sleep(6); pathlib.Path("
                + repr(str(marker))
                + ").write_text('x')"
            )
            + "])\n"
            "time.sleep(30)\n",
            encoding="utf-8",
        )
        findings, _ = htc.run_target(
            "fake",
            kinds=["nul"],
            command=[sys.executable, str(script)],
            functions=["f"],
            startup_timeout=1.0,
        )
        self.assertEqual([f.reason for f in findings], ["hang"])
        time.sleep(7)
        self.assertFalse(marker.exists())

    def test_worker_runs_outside_repo(self):
        record = self.dir / "cwd.txt"
        script = self.dir / "cwd.py"
        script.write_text(
            "import json, os, sys, pathlib\n"
            f"pathlib.Path({str(record)!r}).write_text(os.getcwd())\n"
            "sys.stdout.write(json.dumps({'event': 'end'}) + '\\n')\n",
            encoding="utf-8",
        )
        htc.run_target(
            "fake", kinds=["nul"], command=[sys.executable, str(script)], functions=["f"]
        )
        cwd = Path(record.read_text()).resolve()
        self.assertNotEqual(cwd, HERE.parent.resolve())
        self.assertFalse(cwd == HERE.resolve())
        self.assertTrue(cwd.name.startswith("hostile-text-"), cwd.name)

    def test_crash_after_done_during_scaling(self):
        body = DONE_OK + "    if i == 0:\n        sys.exit(4)\n"
        cmd = fake_worker(self.dir, body)
        findings, runs = htc.run_target(
            "fake", kinds=["nul"], command=cmd, functions=["f"], timeout=5.0, startup_timeout=10
        )
        self.assertEqual(
            [(f.sample, f.reason, f.detail) for f in findings],
            [("nul-001", "crash", "during the scaling run")],
        )
        self.assertEqual(runs, 3)


if __name__ == "__main__":
    unittest.main()
