#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Tests for tools/check_flatpak_repo.py: GVariant, OpenPGP packets and the check itself.

No network: every repository is served by a fake transport. The recorded fixtures below were
written once with GLib (GVariant) and gpg (a throwaway test key, "Vilna Test Key
<test-key@example.org>", made with a faked clock); the refs, dates and the key are made up.
Parsing them pins the reader to what GLib and gpg really write.

Run: python3 tools/test_check_flatpak_repo.py   (or pytest tools/test_check_flatpak_repo.py)
"""

from __future__ import annotations

import base64
import contextlib
import gzip
import hashlib
import io
import json
import random
import re
import sys
import tempfile
import unittest
import urllib.error
from pathlib import Path
from typing import ClassVar
from unittest import mock

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))

import check_flatpak_repo as cfr  # after sys.path.insert above

BASE = "https://repo.example.org/repo/"
LANGS = ("uk", "en", "es", "pl", "de", "fr", "it", "ro", "cs", "lt", "ca", "ca@valencia", "gl",
         "eu", "pt")  # fmt: skip
# "Vilna apps" in each language, as a repository title could be.
TITLES = {
    "uk": "Програми Вільної", "en": "Vilna apps", "es": "Aplicaciones de Vilna",
    "pl": "Aplikacje Vilny", "de": "Vilna-Programme", "fr": "Applications de Vilna",
    "it": "Applicazioni di Vilna", "ro": "Aplicațiile Vilna", "cs": "Aplikace Vilny",
    "lt": "Vilnos programėlės", "ca": "Aplicacions de Vilna", "ca@valencia": "Aplicacions de Vilna",
    "gl": "Aplicacións de Vilna", "eu": "Vilnaren aplikazioak", "pt": "Aplicações da Vilna",
}  # fmt: skip

# --- recorded with GLib and gpg (see the module docstring) ------------------------------
KEY_FPR = "a0b70b4f86d51f1225b57c43ce0e381ad55ce73d"
SUMMARY = bytes.fromhex(
    "6170702f6f72672e6578616d706c652e5265636f726465642f7838365f36342f737461626c650000e1100000"
    "00000000f7f64c840928b0f55d0adb43535731bf107198114d6bdcbc7ccb033a6cd51bef6f73747265652e63"
    "6f6d6d69742e74696d657374616d700000000000730f026c007418232827000072756e74696d652f6f72672e"
    "6578616d706c652e5265636f726465642e4c6f63616c652f7838365f36342f737461626c6500000000000000"
    "d20400000000000054b5becd9704c85967835b64ce4412685d8442dab42c7be620ddd929df3434616f737472"
    "65652e636f6d6d69742e74696d657374616d700000000000730f026c0074182328327600fe00000000000000"
    "6f73747265652e73756d6d6172792e6c6173742d6d6f6469666965640000000000000000730f107c00741d00"
    "000000006f73747265652e73756d6d6172792e6d6f64650000000000617263686976652d7a32000073140000"
    "6f73747265652e7374617469632d64656c746173000000006637663634633834303932386230663535643061"
    "6462343335333537333162663130373139383131346436626463626337636362303333613663643531626566"
    "0000000000000000000000000000000000000000000000000000000000000000000000000000000000617941"
    "6c00617b73767d152b56e40201"
)
SUMMARY_SIG = bytes.fromhex(
    "6f73747265652e67706773696773000088750400160a001d162104a0b70b4f86d51f1225b57c43ce0e381ad5"
    "5ce73d0502730f10bf000a0910ce0e381ad55ce73dff9500fb0528100aed27c3f040b666143bfc59ca61eea9"
    "50a93b58d3c18c20360d174ba10100ff51754e134fc3570eaa4e9d117281344f74eaca938ffacbf930cb4605"
    "00bb0977006161790f8d"
)
COMMIT = bytes.fromhex(
    "5265636f726465642064656d6f00000000000000730f026c7a26e5efd2d29daaa87ae8aa9cc9f0dd72a8805f"
    "bcfd50444a2fa68ee2ed7dd12b3ec4b0aa09a5dae48608b575ba606c4c46fe7da6fcdcb386888ac30a66e495"
    "380f0e000000"
)
INDEX = bytes.fromhex(
    "7838365f36340000fc14ecad36a501220fb9a50c2189f6bb7a691d403a37fe1f267f68136bcb20a62020072b"
    "000000002c"
)
KEY = bytes.fromhex(
    "98330470dbd88016092b06010401da470f0101074014c96538fd4907ffa4aabb466053aa8610d7fa07c992e7"
    "5a19062bdd81ce0bf1b42556696c6e612054657374204b6579203c746573742d6b6579406578616d706c652e"
    "6f72673e88900413160a0038162104a0b70b4f86d51f1225b57c43ce0e381ad55ce73d050270dbd880021b03"
    "050b0908070206150a09080b020416020301021e01021780000a0910ce0e381ad55ce73dba6800fe2ac819dd"
    "da9cbc9fa5babb7d44ec9294629229912508b7c793083969df280b9c01009ec19643229327d17a92ddf8ef4a"
    "3e6b941fbdcd21df79d4596834cc93f2d902"
)
RECORDED_MODIFIED = 1930367100  # 2031-03-04 05:05:00 UTC
RECORDED_SIGNED = 1930367167  # 2031-03-04 05:06:07 UTC
RECORDED_C1 = hashlib.sha256(b"recorded-demo-app").hexdigest()
RECORDED_C2 = hashlib.sha256(b"recorded-demo-locale").hexdigest()


def recorded_repository() -> dict[str, bytes]:
    files = {
        "config": b"[core]\nrepo_version=1\nmode=archive-z2\n",
        "summary": SUMMARY,
        "summary.sig": SUMMARY_SIG,
        "summary.idx": INDEX,
        "summary.idx.sig": SUMMARY_SIG,
        f"summaries/{hashlib.sha256(SUMMARY).hexdigest()}.gz": gzip.compress(SUMMARY, mtime=0),
        cfr.delta_path(RECORDED_C1) or "": b"superblock",
    }
    for ref, commit in (
        ("app/org.example.Recorded/x86_64/stable", RECORDED_C1),
        ("runtime/org.example.Recorded.Locale/x86_64/stable", RECORDED_C2),
    ):
        files[cfr.object_path(commit, "commit")] = COMMIT
        files["refs/heads/" + ref] = commit.encode() + b"\n"
    for name in (b"rec-tree", b"rec-meta"):
        kind = "dirtree" if name == b"rec-tree" else "dirmeta"
        files[cfr.object_path(hashlib.sha256(name).hexdigest(), kind)] = b"x"
    return files


class Recorder:
    """A fake transport that remembers every request."""

    def __init__(self, files: dict[str, bytes], times: dict[str, int] | None = None,
                 answers: dict[str, cfr.Response] | None = None) -> None:  # fmt: skip
        self.inner = cfr.fake_transport(files, BASE, times)
        self.answers = answers or {}
        self.calls: list[tuple[str, str]] = []

    def __call__(self, method: str, url: str, limit: int) -> cfr.Response:
        self.calls.append((method, url))
        rel = url[len(BASE) :]
        if rel in self.answers:
            return self.answers[rel]
        return self.inner(method, url, limit)


def run(files: dict[str, bytes], *args: str, **kw) -> tuple[int, str, str, Recorder]:
    transport = Recorder(files, **kw)
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        code = cfr.main([BASE, *args], transport=transport)
    return code, out.getvalue(), err.getvalue(), transport


def check(files: dict[str, bytes], **kw) -> cfr.Report:
    transport = Recorder(files, **{k: kw.pop(k) for k in ("times", "answers") if k in kw})
    return cfr.Checker(BASE, transport, **kw).run()


def codes(report: cfr.Report, level: str = cfr.ERROR) -> list[str]:
    return [f.code for f in report.findings if f.level == level]


class GVariant(unittest.TestCase):
    # Bytes as GLib 2.84 writes them.
    GOLDEN = (
        ("(si)", "666f6f00ffffffff04", ("foo", -1)),
        ("as", "686900627965000307", ["hi", "bye"]),
        ("a{sv}", "6100000000000000050000000000000000740213", [("a", ("t", 5))]),
        ("()", "00", ()),
        ("mi", "", None),
        ("ms", "780000", "x"),
        ("(ys)", "0100", (1, "")),
        ("a(yi)", "01000000020000000300000004000000", [(1, 2), (3, 4)]),
        ("(ty)", "01000000000000000200000000000000", (1, 2)),
    )

    def test_golden_values(self):
        for code, data, value in self.GOLDEN:
            with self.subTest(code=code):
                self.assertEqual(cfr.unpack(code, bytes.fromhex(data)), value)
                self.assertEqual(cfr.pack(code, value).hex(), data)

    def test_recorded_summary(self):
        refs, meta = cfr.unpack(cfr.SUMMARY_TYPE, SUMMARY)
        self.assertEqual([r[0] for r in refs], ["app/org.example.Recorded/x86_64/stable",
                         "runtime/org.example.Recorded.Locale/x86_64/stable"])  # fmt: skip
        self.assertEqual(bytes(refs[0][1][1]).hex(), RECORDED_C1)
        md = cfr.vardict(meta)
        self.assertEqual(cfr.be64(md["ostree.summary.last-modified"][1]), RECORDED_MODIFIED)
        self.assertEqual(md["ostree.summary.mode"], ("s", "archive-z2"))
        self.assertEqual(cfr.pack(cfr.SUMMARY_TYPE, (refs, meta)), SUMMARY)

    def test_recorded_commit_and_index(self):
        commit = cfr.unpack(cfr.COMMIT_TYPE, COMMIT)
        self.assertEqual(commit[3], "Recorded demo")
        self.assertEqual(bytes(commit[6]).hex(), hashlib.sha256(b"rec-tree").hexdigest())
        self.assertEqual(cfr.be64(commit[5]), RECORDED_MODIFIED - 3600)
        subs, _ = cfr.unpack(cfr.INDEX_TYPE, INDEX)
        self.assertEqual(subs[0][0], "x86_64")
        self.assertEqual(bytes(subs[0][1][0]).hex(), hashlib.sha256(SUMMARY).hexdigest())

    def test_titles_in_15_languages(self):
        for lang in LANGS:
            meta = [("xa.title", ("s", TITLES[lang]))]
            data = cfr.pack(cfr.SUMMARY_TYPE, ([], meta))
            self.assertEqual(cfr.vardict(cfr.unpack(cfr.SUMMARY_TYPE, data)[1])["xa.title"][1],
                             TITLES[lang])  # fmt: skip

    def test_big_offsets(self):
        value = ["x" * 70_000, "y"]
        self.assertEqual(cfr.unpack("as", cfr.pack("as", value)), value)

    def test_bad_types_and_values(self):
        for code in ("a" * 200 + "y", "(", "{sv", "{vs}", "z", "ay)"):
            with self.subTest(code=code), self.assertRaises(cfr.ParseError):
                cfr.gtype(code)
        bad = (
            ("s", b"abc"), ("s", b"a\x00b\x00"), ("s", b"\xff\x00"), ("t", b"\x00"),
            ("b", b"\x02"), ("as", b"hi\x00\xff"), ("v", b"\x01\x02"), ("v", b"\x00zz"),
            ("()", b"\x01"), ("(si)", b"\x00"), ("ms", b"x"), ("a(yi)", b"\x00" * 7),
            ("aay", b"abcd\x04\x02"), ("aay", b"ab\x05\x02"),
        )  # fmt: skip
        for code, data in bad:
            with self.subTest(code=code, data=data), self.assertRaises(cfr.ParseError):
                cfr.unpack(code, data)

    def test_broken_summaries_raise_only_parse_errors(self):
        rng = random.Random(1172)
        for _ in range(3000):
            data = bytearray(SUMMARY)
            for _flip in range(rng.randint(1, 6)):
                data[rng.randrange(len(data))] = rng.randrange(256)
            cut = bytes(data[: rng.randint(0, len(data))])
            for sample in (bytes(data), cut):
                try:
                    cfr.unpack(cfr.SUMMARY_TYPE, sample)
                except cfr.ParseError:
                    pass

    def test_delta_paths(self):
        zeros, ones = "0" * 64, "f" * 64
        self.assertEqual(cfr.delta_path(zeros), "deltas/AA/" + "A" * 41 + "/superblock")
        self.assertEqual(cfr.checksum_b64(ones), "_" * 42 + "8")
        self.assertEqual(cfr.delta_path(f"{zeros}-{ones}"),
                         "deltas/AA/" + "A" * 41 + "-" + "_" * 42 + "8/superblock")  # fmt: skip
        for bad in ("../x", "x" * 64, zeros + "-", "-".join([zeros] * 3), "AB" * 32):
            self.assertIsNone(cfr.delta_path(bad))


class OpenPGP(unittest.TestCase):
    def test_recorded_signature_and_key(self):
        sigs = cfr.vardict(cfr.unpack(cfr.SIG_TYPE, SUMMARY_SIG))["ostree.gpgsigs"]
        self.assertEqual(sigs[0], "aay")
        sig = cfr.read_signature(bytes(sigs[1][0]))
        self.assertEqual((sig.version, sig.created, sig.issuer), (4, RECORDED_SIGNED, KEY_FPR))
        self.assertEqual(cfr.key_fingerprint(KEY), KEY_FPR)

    def test_key_files(self):
        with tempfile.TemporaryDirectory() as tmp:
            binary = Path(tmp) / "key.gpg"
            binary.write_bytes(KEY)
            repo = Path(tmp) / "vilna.flatpakrepo"
            repo.write_text("[Flatpak Repo]\nTitle=Vilna\nGPGKey=" + base64.b64encode(KEY).decode()
                            + "\n", encoding="utf-8")  # fmt: skip
            self.assertEqual(cfr.read_key_file(binary), KEY_FPR)
            self.assertEqual(cfr.read_key_file(repo), KEY_FPR)

    def test_v6_key_fingerprint(self):
        body = b"\x06" + bytes(range(1, 60))  # a made-up v6 key packet body
        packet = b"\xc6" + bytes([len(body)]) + body
        expected = hashlib.sha256(b"\x9b" + len(body).to_bytes(4, "big") + body).hexdigest()
        self.assertEqual(cfr.key_fingerprint(packet), expected)

    def test_hostile_packets(self):
        good = cfr.fake_signature(1_900_000_000)
        bad = (b"", b"\x00", b"\xc2", b"\xc2\xff", b"\xc2\xe5abc", b"\xc2\x10abc", b"\xcb\x01x",
               b"\x8b", good[:-3], b"\xc2\x02\x03\x00", good[:2] + b"\x05" + good[3:])  # fmt: skip
        for data in bad:
            with self.subTest(data=data), self.assertRaises(cfr.ParseError):
                cfr.read_signature(data)
        with self.assertRaises(cfr.ParseError):
            cfr.key_fingerprint(good)


class Whole(unittest.TestCase):
    def test_made_up_repository_is_whole(self):
        code, out, err, transport = run(cfr.fake_repository())
        self.assertEqual(code, 0, err)
        self.assertEqual(out.count("\n"), 1)
        self.assertTrue(out.startswith("OK flatpak repo whole: 2 refs, "))
        self.assertIn("signed", out)
        self.assertIn("0 errors, 0 warnings", err)
        self.assertTrue(all(m in ("GET", "HEAD") for m, _u in transport.calls))
        self.assertTrue(all(u.startswith(BASE) for _m, u in transport.calls))

    def test_recorded_repository_with_its_key(self):
        report = check(recorded_repository(), key=KEY_FPR, sample_size=10)
        self.assertEqual(report.exit_code(), 0, report.details())
        self.assertEqual(report.summary_time, RECORDED_MODIFIED)
        self.assertEqual(report.sampled, report.present)
        self.assertEqual(report.sampled, 3 + 2 * cfr.DEFAULT_DEEP - 2)  # 2 commits, 1 delta, trees

    def test_another_key_is_an_error(self):
        report = check(recorded_repository(), key="1" * 40)
        self.assertIn("signature", codes(report))

    def test_no_summary_idx_is_a_warning(self):
        files = cfr.fake_repository()
        del files["summary.idx"]
        report = check(files)
        self.assertEqual(report.exit_code(), 0)
        self.assertIn("index", codes(report, cfr.WARNING))

    def test_self_check_without_address(self):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            self.assertEqual(cfr.main([]), 0)
        self.assertRegex(out.getvalue(), r"0 errors?, 0 warnings?")

    def test_uploader_order(self):
        self.assertEqual(cfr.uploader_problems(), [])
        cases = {
            'LAST = ("summary.idx", "summary.idx.sig", "summary.sig", "summary")\n': [],
            'LAST = ("summary", "summary.idx", "summary.idx.sig", "summary.sig")\n': ["end with"],
            'LAST = ("summary.idx", "summary")\n': ["lacks summary.idx.sig, summary.sig"],
            "FIRST = 1\n": ["no LAST"],
            "def broken(:\n": ["not readable"],
            "(" * 10_000: ["not readable"],
        }
        for text, wanted in cases.items():
            with tempfile.TemporaryDirectory() as tmp, self.subTest(text=text[:40]):
                path = Path(tmp) / cfr.UPLOADER
                path.parent.mkdir(parents=True)
                path.write_text(text, encoding="utf-8")
                found = cfr.uploader_problems(Path(tmp))
                self.assertEqual(len(found), len(wanted), found)
                for word, problem in zip(wanted, found, strict=True):
                    self.assertIn(word, problem)
        with tempfile.TemporaryDirectory() as tmp:
            self.assertIn("cannot be read", cfr.uploader_problems(Path(tmp))[0])
            path = Path(tmp) / cfr.UPLOADER
            path.parent.mkdir(parents=True)
            path.write_bytes(b"\xff" * 10)
            self.assertIn("not readable", cfr.uploader_problems(Path(tmp))[0])
            path.write_bytes(b"#" * (cfr.MAX_SOURCE + 1))
            self.assertIn("bigger than", cfr.uploader_problems(Path(tmp))[0])

    def test_sample_is_the_same_for_the_same_summary(self):
        refs = {f"app/org.example.A{n}/x86_64/stable": hashlib.sha256(bytes([n])).hexdigest()
                for n in range(40)}  # fmt: skip
        files = cfr.fake_repository(refs)
        first = Recorder(files)
        second = Recorder(files)
        cfr.Checker(BASE, first, sample_size=5, deep=0).run()
        cfr.Checker(BASE, second, sample_size=5, deep=0).run()
        heads = [u for m, u in first.calls if m == "HEAD"]
        self.assertEqual(len(heads), 5)
        self.assertEqual(heads, [u for m, u in second.calls if m == "HEAD"])
        third = Recorder(files)
        cfr.Checker(BASE, third, sample_size=5, deep=0, seed="other").run()
        self.assertNotEqual(heads, [u for m, u in third.calls if m == "HEAD"])

    def test_sample_zero_checks_no_objects(self):
        report = check(cfr.fake_repository(), sample_size=0)
        self.assertEqual((report.sampled, report.exit_code()), (0, 0))


class Broken(unittest.TestCase):
    def setUp(self) -> None:
        self.files = cfr.fake_repository()
        self.commits = sorted(k for k in self.files if k.endswith(".commit"))

    def test_missing_commit_object(self):
        del self.files[self.commits[0]]
        code, out, err, _t = run(self.files)
        self.assertEqual(code, 1)
        self.assertTrue(out.startswith("FAIL flatpak repo not whole: "))
        self.assertIn(self.commits[0], err)

    def test_missing_tree_found_by_deep(self):
        tree = next(k for k in self.files if k.endswith(".dirtree"))
        del self.files[tree]
        self.assertEqual(check(self.files).missing, [tree])
        self.assertEqual(check(self.files, deep=0).exit_code(), 0)

    def test_missing_delta(self):
        files = recorded_repository()
        del files[cfr.delta_path(RECORDED_C1)]
        report = check(files)
        self.assertEqual(report.missing, [cfr.delta_path(RECORDED_C1)])

    def test_summary_problems(self):
        self.assertEqual(check({}).exit_code(), 1)
        broken = dict(self.files, summary=b"\x01\x02\x03")
        self.assertIn("summary", codes(check(broken)))
        down = check(self.files, answers={"summary": cfr.Response(0, error="TimeoutError")})
        self.assertEqual(down.exit_code(), 1)
        self.assertTrue(down.line().startswith("FAIL flatpak repo not checked: "))
        big = check(self.files, answers={"summary": cfr.Response(200, too_big=True)})
        self.assertEqual(big.exit_code(), 1)

    def test_unsigned_and_stale_signature(self):
        del self.files["summary.sig"]
        report = check(self.files)
        self.assertFalse(report.signed)
        self.assertIn("missing", codes(report))
        old = cfr.pack(cfr.SIG_TYPE, [("ostree.gpgsigs", ("aay", [cfr.fake_signature(1_000)]))])
        report = check(dict(self.files, **{"summary.sig": old}))
        self.assertIn("signature", codes(report))
        empty = cfr.pack(cfr.SIG_TYPE, [("other", ("s", "x"))])
        self.assertIn("signature", codes(check(dict(self.files, **{"summary.sig": empty}))))

    def test_stale_summary_idx(self):
        other = cfr.fake_repository({"app/org.example.Demo/x86_64/stable": "ab" * 32})
        old = next(k for k in other if k.startswith("summaries/"))
        files = dict(self.files)
        files["summary.idx"] = other["summary.idx"]
        files[old] = other[old]
        self.assertIn("stale", codes(check(files)))

    def test_sub_summary_missing_corrupt_or_misnamed(self):
        sub = next(k for k in self.files if k.startswith("summaries/"))
        missing = dict(self.files)
        del missing[sub]
        self.assertIn("missing", codes(check(missing)))
        self.assertIn("index", codes(check(dict(self.files, **{sub: b"not gzip"}))))
        renamed = dict(self.files, **{sub: gzip.compress(self.files["summary"] + b"")})
        self.assertEqual(check(renamed).exit_code(), 0)
        misnamed = cfr.pack(cfr.SUMMARY_TYPE, ([], []))
        report = check(dict(self.files, **{sub: gzip.compress(misnamed)}))
        self.assertIn("index", codes(report, cfr.WARNING))

    def test_refs_heads(self):
        ref = next(k for k in self.files if k.startswith("refs/heads/"))
        self.assertIn("stale", codes(check(dict(self.files, **{ref: b"cd" * 32}))))
        files = dict(self.files)
        del files[ref]
        report = check(files)
        self.assertEqual(report.exit_code(), 0)
        self.assertIn("ref", codes(report, cfr.WARNING))

    def test_upload_order(self):
        late = {self.commits[0]: 1_800_000_000 + 60}
        self.assertIn("order", codes(check(self.files, times=late)))
        close = {self.commits[0]: 1_800_000_000 + cfr.CLOCK_SLACK}
        self.assertEqual(check(self.files, times=close).exit_code(), 0)
        future = cfr.fake_repository(when=1_900_000_000)
        refs, meta = cfr.unpack(cfr.SUMMARY_TYPE, future["summary"])
        meta = [(k, ("t", cfr.be64(1_800_000_000)) if k == "ostree.summary.last-modified" else v)
                for k, v in meta]  # fmt: skip
        future["summary"] = cfr.pack(cfr.SUMMARY_TYPE, (refs, meta))
        self.assertIn("order", codes(check(future)))

    def test_config(self):
        del self.files["config"]
        self.assertIn("missing", codes(check(self.files)))
        bare = dict(self.files, config=b"[core]\nmode=bare\n")
        self.assertIn("config", codes(check(bare)))
        junk = dict(self.files, config=b"\xff\xfe junk")
        self.assertIn("config", codes(check(junk)))

    def test_redirect_and_server_errors(self):
        answers = {self.commits[0]: cfr.Response(301), self.commits[1]: cfr.Response(500)}
        report = check(self.files, answers=answers)
        messages = " ".join(f.message for f in report.errors)
        self.assertIn("redirect (not followed)", messages)
        self.assertIn("HTTP 500", messages)


class Hostile(unittest.TestCase):
    def test_hostile_ref_names_are_escaped_and_not_followed(self):
        refs = {
            "app/\x1b[2Jevil\u202e/x86_64/stable": "01" * 32,
            "../../../etc/passwd": "02" * 32,
            "app/Вільна/x86_64/stable": "03" * 32,
            "app/%2e%2e/x/stable": "04" * 32,
        }
        files = cfr.fake_repository(refs)
        code, out, err, transport = run(files, "--sample", "10")
        self.assertEqual(code, 0, err)
        for text in (out, err):
            self.assertNotIn("\x1b", text)
            self.assertNotIn("\u202e", text)
        self.assertIn("\\x1b[2Jevil\\u202e", err)
        for _m, url in transport.calls:
            rel = url[len(BASE) :]
            self.assertNotIn("..", rel)
            self.assertNotIn("%", rel)
            self.assertRegex(rel, r"^[A-Za-z0-9._/-]+$")
        self.assertEqual(len([w for w in codes(check(files, sample_size=10), cfr.WARNING)
                              if w == "ref"]), 4)  # fmt: skip

    def test_ref_names_in_15_languages(self):
        refs = {f"app/{lang}-{TITLES[lang]}/x86_64/stable": hashlib.sha256(lang.encode()).hexdigest()
                for lang in LANGS}  # fmt: skip
        report = check(cfr.fake_repository(refs), sample_size=20)
        self.assertEqual(report.refs, 15)
        self.assertEqual(report.exit_code(), 0)

    def test_too_many_refs(self):
        refs = {f"app/org.example.A{n}/x86_64/stable": hashlib.sha256(bytes([n])).hexdigest()
                for n in range(5)}  # fmt: skip
        with mock.patch.object(cfr, "MAX_REFS", 3):
            report = check(cfr.fake_repository(refs))
        self.assertIn("summary", codes(report))

    def test_bad_urls(self):
        for url in (
            "http://repo.example.org/repo/",
            "https://user:secret-pw@repo.example.org/",
            "https://repo.example.org/repo/?x=1",
            "https://repo.example.org/re po/",
            "ftp://repo.example.org/",
            "https:///repo/",
            "https://repo.example.org/\n",
        ):
            err = io.StringIO()
            with contextlib.redirect_stderr(err), contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(cfr.main([url], transport=Recorder({})), 2)
            self.assertNotIn("secret-pw", err.getvalue())

    def test_usage(self):
        for args in (
            ["--bogus"],
            [BASE, BASE],
            [BASE, "--sample"],
            [BASE, "--sample", "-1"],
            [BASE, "--deep", "x"],
            [BASE, "--sample", str(cfr.MAX_SAMPLE + 1)],
        ):
            err = io.StringIO()
            with contextlib.redirect_stderr(err), contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(cfr.main(args, transport=Recorder({})), 2)
            self.assertIn("usage:", err.getvalue())

    def test_bad_key_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "k"
            path.write_bytes(b"-----BEGIN PGP PUBLIC KEY BLOCK-----")
            err = io.StringIO()
            with contextlib.redirect_stderr(err), contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(cfr.main([BASE, "--key", str(path)], transport=Recorder({})), 2)
            self.assertIn("cannot read the key", err.getvalue())

    def test_json_details(self):
        files = cfr.fake_repository()
        del files[min(k for k in files if k.endswith(".commit"))]
        code, out, err, _t = run(files, "--json")
        self.assertEqual(code, 1)
        data = json.loads(err)
        self.assertFalse(data["whole"])
        self.assertEqual(len(data["missing"]), 1)
        self.assertEqual(out.count("\n"), 1)

    def test_long_server_values_are_cut(self):
        line = cfr.shown("x" * 10_000)
        self.assertLessEqual(len(line), cfr.MAX_SHOWN)
        self.assertEqual(cfr.shown("a\x00b\x7f\u2066"), "a\\x00b\\x7f\\u2066")


class Edges(unittest.TestCase):
    """Cases found by mutating the checker: each fails when one condition is dropped."""

    def setUp(self) -> None:
        self.when = 1_900_000_000
        self.files = cfr.fake_repository(when=self.when)

    def sig(self, value: tuple[str, object]) -> bytes:
        return cfr.pack(cfr.SIG_TYPE, [("ostree.gpgsigs", value)])

    def test_signature_older_than_summary(self):
        self.files["summary.sig"] = self.sig(("aay", [cfr.fake_signature(self.when - 3600)]))
        report = check(self.files)
        self.assertIn("signature", codes(report))
        self.files["summary.sig"] = self.sig(("aay", [cfr.fake_signature(self.when - 60)]))
        self.assertEqual(check(self.files).exit_code(), 0)

    def test_signature_of_another_type_or_empty(self):
        for value in (("s", "not a signature"), ("aay", [])):
            self.files["summary.sig"] = self.sig(value)
            self.assertIn("signature", codes(check(self.files)), value)

    def test_config_too_big_is_not_read(self):
        too_big = cfr.Response(200, {}, b"[core]\nmode=archive-z2\n", too_big=True)
        report = check(self.files, answers={"config": too_big})
        self.assertIn("fetch", codes(report))

    def test_offset_table_of_a_wrong_size(self):
        body = b"a" * 299 + b"\x00"
        for tail in (b"\x00", b"\x00\x00\x00"):
            data = body + tail + len(body).to_bytes(2, "little")  # table of 3 or 5 bytes
            with self.assertRaises(cfr.ParseError):
                cfr.unpack(cfr.gtype("as"), data)

    def test_too_many_sub_summaries(self):
        digest = bytes.fromhex(hashlib.sha256(self.files["summary"]).hexdigest())
        subs = [(f"arch{n}", (digest, [], [])) for n in range(cfr.MAX_SUBSUMMARIES + 1)]
        self.files["summary.idx"] = cfr.pack(cfr.INDEX_TYPE, (subs, []))
        report = check(self.files)
        self.assertIn("index", codes(report, cfr.WARNING))
        self.assertNotIn("index", codes(report))


class RealTransport(unittest.TestCase):
    """The urllib transport, with urllib replaced: no request leaves the machine."""

    def test_only_get_and_head(self):
        for method in ("PUT", "POST", "DELETE"):
            with self.assertRaises(ValueError):
                cfr.http_transport(method, BASE + "summary", 10)

    def test_answers_errors_and_limits(self):
        class Answer:
            status = 200
            headers: ClassVar[dict[str, str]] = {"Last-Modified": "Tue, 04 Mar 2031 05:05:00 GMT"}

            def __enter__(self):
                return self

            def __exit__(self, *exc):
                return False

            def read(self, n):
                return b"y" * min(n, 50)

        class Opener:
            def __init__(self, result):
                self.result = result
                self.requests = []

            def open(self, request, timeout):
                self.requests.append(request)
                if isinstance(self.result, Exception):
                    raise self.result
                return self.result

        opener = Opener(Answer())
        with mock.patch.object(cfr.urllib.request, "build_opener", return_value=opener):
            got = cfr.http_transport("GET", BASE + "summary", 10)
        self.assertEqual((got.status, got.too_big, len(got.body)), (200, True, 10))
        self.assertEqual(got.headers["last-modified"], Answer.headers["Last-Modified"])
        self.assertEqual(opener.requests[0].get_method(), "GET")
        missing = urllib.error.HTTPError(BASE, 404, "Not Found", {}, None)
        with mock.patch.object(cfr.urllib.request, "build_opener", return_value=Opener(missing)):
            self.assertEqual(cfr.http_transport("HEAD", BASE + "x", 0).status, 404)
        down = urllib.error.URLError("no route")
        with mock.patch.object(cfr.urllib.request, "build_opener", return_value=Opener(down)):
            got = cfr.http_transport("GET", BASE + "summary", 10)
        self.assertEqual((got.status, got.error), (0, "URLError"))

    def test_redirects_are_not_followed(self):
        handler = cfr._NoRedirect()
        self.assertIsNone(handler.redirect_request(None, None, 301, "Moved", {}, "https://x/"))

    def test_no_writing_and_no_processes(self):
        source = Path(cfr.__file__).read_text(encoding="utf-8")
        for word in ("subprocess", "os.system", "eval(", "exec(", '"PUT"', '"POST"', "write_bytes",
                     "write_text", "os.open(", "shutil"):  # fmt: skip
            self.assertNotIn(word, source)
        # The only file it opens: the uploader of this repository, for reading.
        self.assertEqual(re.findall(r"(?<![\w.])open\(([^)]*)\)", source),
                         ['root / UPLOADER, "rb"'])  # fmt: skip
        self.assertIsNone(re.search(r"method=\"(?!GET|HEAD)", source))


if __name__ == "__main__":
    unittest.main()
