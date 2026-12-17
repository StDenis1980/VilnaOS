#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Tests of tools/agent_action_log.py (D178): reading, fields, the hash chain, the summary,
the check for private data, the command line and the 15 languages.

Every log is made up here, in a temporary folder. Nothing uses the network, root or the
real state folder of Gloxi.
"""

from __future__ import annotations

import contextlib
import hashlib
import io
import json
import os
import random
import subprocess
import sys
import tempfile
import unittest
from datetime import UTC, datetime, timedelta
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import agent_action_log as aal  # noqa: E402

TOOL = HERE / "agent_action_log.py"
NOW = datetime(2026, 12, 16, 12, 0, tzinfo=UTC)
ON = {"VILNA_AGENT_ACTION_LOG": "1"}
LANGS = (
    "uk",
    "en",
    "es",
    "pl",
    "de",
    "fr",
    "it",
    "ro",
    "cs",
    "lt",
    "ca",
    "ca@valencia",
    "gl",
    "eu",
    "pt",
)

# Invented IBANs that pass the mod-97 check (made from invented account numbers).
IBAN_ES = "ES91" + "21000418450200051332"
IBAN_DE = "DE89" + "370400440532013000"


def make(i: int, prev: str, **kw: object) -> dict:
    when = datetime(2026, 12, 1, 10, 0, tzinfo=UTC) + timedelta(minutes=i)
    d: dict = {
        "ts": when.strftime("%Y-%m-%dT%H:%M:%SZ"),
        "actor": "gloxi",
        "tool": "files.read",
        "risk": "R1",
        "args_summary": f"read note {i}",
        "result": "ok",
        "prev_hash": prev,
    }
    d.update(kw)
    d["hash"] = aal.compute_hash(str(d["prev_hash"]), d)
    return d


def chain(n: int, **kw: object) -> list[dict]:
    out: list[dict] = []
    prev = aal.GENESIS
    for i in range(n):
        d = make(i, prev, **kw)
        out.append(d)
        prev = d["hash"]
    return out


def relink(recs: list[dict]) -> list[dict]:
    """Recompute the chain of records, as someone who rewrites the log would."""
    out = []
    prev = aal.GENESIS
    for i, r in enumerate(recs):
        d = dict(r)
        d["prev_hash"] = prev
        d["hash"] = aal.compute_hash(prev, d)
        out.append(d)
        prev = d["hash"]
        del i
    return out


def dump(recs: list[dict], newline: bool = True) -> str:
    text = "\n".join(json.dumps(r, ensure_ascii=False) for r in recs)
    return text + ("\n" if newline and recs else "")


class Base(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self._tmp.name)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def log(self, content: str | bytes, name: str = "actions.jsonl") -> Path:
        p = self.dir / name
        if isinstance(content, str):
            content = content.encode("utf-8")
        p.write_bytes(content)
        return p

    def parse(self, content: str | bytes) -> aal.ParseResult:
        return aal.parse(self.log(content), now=NOW)

    def codes(self, problems: list[aal.Problem]) -> list[str]:
        return [p.code for p in problems]

    def all_problems(self, content: str | bytes) -> list[str]:
        res = self.parse(content)
        return self.codes(res.problems) + self.codes(aal.verify_chain(res.records))

    def run_cli(self, *args: str, env: dict | None = None) -> tuple[int, str, str]:
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            try:
                code = aal.main(list(args), env=ON if env is None else env)
            except SystemExit as e:  # argparse exits by itself
                code = e.code if isinstance(e.code, int) else 2
        return code, out.getvalue(), err.getvalue()


class Reading(Base):
    def test_a_good_log_is_read(self) -> None:
        res = self.parse(dump(chain(5)))
        self.assertEqual((len(res.records), res.problems, res.lines), (5, [], 5))
        self.assertTrue(all(r.valid for r in res.records))

    def test_an_empty_log_is_empty(self) -> None:
        res = self.parse("")
        self.assertEqual((res.records, res.problems), ([], []))

    def test_crlf_line_ends_are_read(self) -> None:
        res = self.parse(dump(chain(3)).replace("\n", "\r\n"))
        self.assertEqual((len(res.records), res.problems), (3, []))

    def test_no_final_newline_but_complete_json_is_read(self) -> None:
        res = self.parse(dump(chain(3), newline=False))
        self.assertEqual((len(res.records), res.problems), (3, []))

    def test_optional_snapshot_id(self) -> None:
        res = self.parse(dump(chain(2, snapshot_id="snap-0001")))
        self.assertEqual(res.problems, [])
        self.assertEqual(res.records[0].data["snapshot_id"], "snap-0001")

    def test_truncated_last_line(self) -> None:
        text = dump(chain(4))
        res = self.parse(text[: len(text) - 25])
        self.assertIn("truncated", self.codes(res.problems))
        self.assertEqual(len(res.records), 3)

    def test_truncated_last_line_with_newline_is_bad_json(self) -> None:
        text = dump(chain(4))
        res = self.parse(text[: len(text) - 25] + "\n")
        self.assertIn("bad_json", self.codes(res.problems))

    def test_broken_line_in_the_middle(self) -> None:
        lines = dump(chain(3)).splitlines()
        lines[1] = lines[1][:20]
        res = self.parse("\n".join(lines) + "\n")
        self.assertIn("bad_json", self.codes(res.problems))

    def test_a_line_that_is_not_an_object(self) -> None:
        res = self.parse("[1, 2]\n")
        self.assertEqual(self.codes(res.problems), ["not_object"])

    def test_a_blank_line(self) -> None:
        lines = dump(chain(3)).splitlines()
        res = self.parse(lines[0] + "\n\n" + "\n".join(lines[1:]) + "\n")
        self.assertEqual(self.codes(res.problems), ["blank"])

    def test_missing_file(self) -> None:
        with self.assertRaises(aal.LogError) as cm:
            aal.parse(self.dir / "nope.jsonl")
        self.assertEqual(cm.exception.key, "missing")

    def test_a_folder_is_not_a_log(self) -> None:
        with self.assertRaises(aal.LogError) as cm:
            aal.parse(self.dir)
        self.assertEqual(cm.exception.key, "not_regular")

    def test_a_symbolic_link_is_not_followed(self) -> None:
        target = self.log(dump(chain(2)), "real.jsonl")
        link = self.dir / "link.jsonl"
        link.symlink_to(target)
        with self.assertRaises(aal.LogError) as cm:
            aal.parse(link)
        self.assertEqual(cm.exception.key, "not_regular")

    def test_a_fifo_does_not_block(self) -> None:
        fifo = self.dir / "fifo.jsonl"
        os.mkfifo(fifo)
        with self.assertRaises(aal.LogError) as cm:
            aal.parse(fifo)
        self.assertEqual(cm.exception.key, "not_regular")

    def test_a_file_over_20_mb(self) -> None:
        p = self.dir / "big.jsonl"
        with p.open("wb") as f:
            f.truncate(aal.MAX_FILE + 1)
        with self.assertRaises(aal.LogError) as cm:
            aal.parse(p)
        self.assertEqual(cm.exception.key, "too_big")

    def test_more_than_100000_lines(self) -> None:
        with self.assertRaises(aal.LogError) as cm:
            aal.parse(self.log(b"{}\n" * (aal.MAX_LINES + 1)))
        self.assertEqual(cm.exception.key, "too_many_lines")

    def test_parse_does_not_change_the_log(self) -> None:
        p = self.log(dump(chain(3)))
        before = (p.read_bytes(), p.stat().st_mtime_ns, sorted(os.listdir(self.dir)))
        aal.parse(p, now=NOW)
        after = (p.read_bytes(), p.stat().st_mtime_ns, sorted(os.listdir(self.dir)))
        self.assertEqual(before, after)


class Fields(Base):
    def one(self, **kw: object) -> list[str]:
        return self.codes(self.parse(dump(chain(1, **kw))).problems)

    def raw(self, **kw: object) -> list[str]:
        d = chain(1)[0]
        d.update(kw)
        return self.codes(self.parse(json.dumps(d) + "\n").problems)

    def test_each_required_field_missing(self) -> None:
        for key in aal.REQUIRED:
            d = chain(1)[0]
            del d[key]
            with self.subTest(key=key):
                self.assertIn(
                    "missing_field", self.codes(self.parse(json.dumps(d) + "\n").problems)
                )

    def test_unknown_field(self) -> None:
        self.assertIn("unknown_field", self.raw(extra="x"))

    def test_field_not_a_string(self) -> None:
        for key, value in (("tool", 5), ("risk", None), ("args_summary", ["a"]), ("ts", 1.5)):
            with self.subTest(key=key):
                self.assertIn("not_string", self.raw(**{key: value}))

    def test_bad_risk_and_result(self) -> None:
        self.assertIn("bad_risk", self.one(risk="R5"))
        self.assertIn("bad_risk", self.one(risk="r1"))
        self.assertIn("bad_result", self.one(result="OK"))
        self.assertIn("bad_result", self.one(result="failed"))

    def test_all_risks_and_results_pass(self) -> None:
        for r in aal.RISKS:
            self.assertEqual(self.one(risk=r), [])
        for r in aal.RESULTS:
            self.assertEqual(self.one(result=r), [])

    def test_actors(self) -> None:
        for ok in ("gloxi", "user", "agent:claude-1", "agent:a.b_c"):
            self.assertEqual(self.one(actor=ok), [], ok)
        for bad in ("root", "agent:", "agent:a b", "Gloxi", "agent:" + "a" * 65, ""):
            self.assertIn("bad_actor", self.one(actor=bad), bad)

    def test_lookalike_actors(self) -> None:
        for look in (
            "gl\u043exi",
            "\u0261loxi",
            "us\u0435r",
            "\u0430gent:x",
            "\uff47loxi",
            "gloxi "[:-1] + "\u0261" * 0,
        ):
            if look == "gloxi":
                continue
            with self.subTest(actor=look):
                self.assertIn("lookalike_actor", self.one(actor=look))

    def test_ts_formats(self) -> None:
        for bad in (
            "2026-12-01 10:00:00Z",
            "2026-12-01T10:00:00+00:00",
            "2026-12-01T11:00:00+01:00",
            "2026-12-01T10:00:00",
            "2026-02-30T10:00:00Z",
            "2026-12-01T25:00:00Z",
            "\uff12\uff10\uff12\uff16-12-01T10:00:00Z",
        ):
            with self.subTest(ts=bad):
                self.assertIn("bad_ts", self.one(ts=bad))
        self.assertEqual(self.one(ts="2026-12-01T10:00:00.123456Z"), [])

    def test_time_in_the_future(self) -> None:
        self.assertIn("future", self.one(ts="2027-01-01T00:00:00Z"))
        self.assertEqual(self.one(ts="2026-12-16T12:03:00Z"), [])

    def test_time_going_backwards_is_a_warning(self) -> None:
        recs = chain(3)
        recs[2] = make(2, recs[1]["hash"], ts="2026-12-01T09:00:00Z")
        probs = self.parse(dump(recs)).problems
        self.assertEqual([(p.code, p.severity) for p in probs], [("backwards", "warning")])

    def test_args_summary_length(self) -> None:
        self.assertEqual(self.one(args_summary="a" * 200), [])
        self.assertIn("long_args", self.one(args_summary="a" * 201))

    def test_tool_shape(self) -> None:
        self.assertIn("bad_tool", self.one(tool=""))
        self.assertIn("bad_tool", self.one(tool="x" * 129))
        self.assertIn("bad_tool", self.one(tool=" files.read"))

    def test_lookalike_tool_is_a_warning(self) -> None:
        probs = self.parse(dump(chain(1, tool="files.r\u0435ad"))).problems
        self.assertEqual([(p.code, p.severity) for p in probs], [("lookalike_tool", "warning")])

    def test_hidden_characters(self) -> None:
        self.assertIn("hidden_chars", self.one(tool="files.\u202eread"))
        self.assertIn("hidden_chars", self.one(actor="gloxi\u200b"))
        probs = self.parse(dump(chain(1, args_summary="read\u200b note"))).problems
        self.assertEqual([(p.code, p.severity) for p in probs], [("hidden_chars", "warning")])

    def test_snapshot_id_shape(self) -> None:
        self.assertIn("bad_snapshot", self.one(snapshot_id=""))
        self.assertIn("bad_snapshot", self.one(snapshot_id="s" * 129))

    def test_hash_shape(self) -> None:
        self.assertIn("bad_hash", self.raw(hash="xyz"))
        self.assertIn("bad_hash", self.raw(prev_hash="A" * 64))
        self.assertIn("bad_hash", self.raw(hash="0" * 63))


class Chain(Base):
    def chain_codes(self, recs: list[dict]) -> list[str]:
        res = self.parse(dump(recs))
        return self.codes(aal.verify_chain(res.records))

    def test_good_chain(self) -> None:
        self.assertEqual(self.chain_codes(chain(6)), [])
        self.assertEqual(self.chain_codes([]), [])

    def test_hash_is_prev_plus_canonical_json(self) -> None:
        d = chain(1)[0]
        body = {k: v for k, v in d.items() if k != "hash"}
        canon = json.dumps(body, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
        want = hashlib.sha256((d["prev_hash"] + canon).encode("utf-8")).hexdigest()
        self.assertEqual(d["hash"], want)

    def test_key_order_does_not_matter(self) -> None:
        d = chain(1)[0]
        reordered = dict(reversed(list(d.items())))
        res = self.parse(json.dumps(reordered) + "\n")
        self.assertEqual(aal.verify_chain(res.records), [])

    def test_changed_record(self) -> None:
        recs = chain(4)
        recs[1]["result"] = "denied"
        self.assertEqual(self.chain_codes(recs), ["changed"])

    def test_changed_and_relinked_is_still_seen_only_if_hash_not_redone(self) -> None:
        recs = chain(4)
        recs[1]["tool"] = "files.delete"
        recs[1]["hash"] = "f" * 64
        self.assertIn("changed", self.chain_codes(recs))

    def test_deleted_middle_record(self) -> None:
        recs = chain(5)
        del recs[2]
        self.assertEqual(self.chain_codes(recs), ["deleted"])

    def test_deleted_first_record(self) -> None:
        self.assertEqual(self.chain_codes(chain(5)[1:]), ["bad_genesis"])

    def test_deleted_last_record_is_seen_only_with_a_head(self) -> None:
        recs = chain(5)
        p = self.log(dump(recs[:4]))
        res = aal.parse(p, now=NOW)
        self.assertEqual(aal.verify_chain(res.records), [])
        (self.dir / "actions.jsonl.head").write_text(
            json.dumps({"records": 5, "hash": recs[4]["hash"]})
        )
        head = aal.read_head(p)
        self.assertEqual(self.codes(aal.check_head(res.records, head)), ["cut_tail"])

    def test_head_matches(self) -> None:
        recs = chain(3)
        p = self.log(dump(recs))
        (self.dir / "actions.jsonl.head").write_text(
            json.dumps({"records": 3, "hash": recs[2]["hash"]})
        )
        res = aal.parse(p, now=NOW)
        self.assertEqual(aal.check_head(res.records, aal.read_head(p)), [])

    def test_head_mismatch(self) -> None:
        recs = chain(3)
        p = self.log(dump(recs))
        (self.dir / "actions.jsonl.head").write_text(json.dumps({"records": 3, "hash": "a" * 64}))
        res = aal.parse(p, now=NOW)
        self.assertEqual(
            self.codes(aal.check_head(res.records, aal.read_head(p))), ["head_mismatch"]
        )

    def test_head_older_than_the_log(self) -> None:
        recs = chain(3)
        p = self.log(dump(recs))
        (self.dir / "actions.jsonl.head").write_text(
            json.dumps({"records": 2, "hash": recs[1]["hash"]})
        )
        res = aal.parse(p, now=NOW)
        probs = aal.check_head(res.records, aal.read_head(p))
        self.assertEqual([(x.code, x.severity) for x in probs], [("head_longer", "warning")])

    def test_bad_heads(self) -> None:
        p = self.log(dump(chain(2)))
        for bad in (
            "",
            "[]",
            '{"records": -1, "hash": "' + "a" * 64 + '"}',
            '{"records": true, "hash": "' + "a" * 64 + '"}',
            '{"records": 2, "hash": "zz"}',
            '{"records": 2}',
            "x" * 2000,
            '{"records": 2, "records": 3, "hash": "' + "a" * 64 + '"}',
        ):
            (self.dir / "actions.jsonl.head").write_text(bad)
            with self.subTest(head=bad[:30]), self.assertRaises(aal.LogError):
                aal.read_head(p)

    def test_reordered_records(self) -> None:
        recs = chain(5)
        recs[1], recs[2] = recs[2], recs[1]
        self.assertIn("reordered", self.chain_codes(recs))

    def test_duplicate_hash(self) -> None:
        recs = chain(3)
        recs.append(dict(recs[2]))
        self.assertIn("duplicate", self.chain_codes(recs))

    def test_duplicate_record_in_the_middle(self) -> None:
        recs = chain(4)
        recs.insert(2, dict(recs[1]))
        codes = self.chain_codes(recs)
        self.assertIn("duplicate", codes)

    def test_record_moved_to_the_end_links_back(self) -> None:
        recs = chain(4)
        moved = recs.pop(1)
        recs.append(moved)
        codes = self.chain_codes(recs)
        self.assertIn("deleted", codes)
        self.assertNotIn("broken", codes)

    def test_restart_from_the_zero_hash_in_the_middle(self) -> None:
        recs = chain(4)
        recs[2:] = relink(chain(2, tool="mail.send"))
        self.assertIn("deleted", self.chain_codes(recs))

    def test_inserted_foreign_record(self) -> None:
        recs = chain(3)
        other = chain(2, tool="mail.send")[1]
        recs.insert(2, other)
        self.assertTrue(self.chain_codes(recs))

    def test_whole_log_rewritten_is_not_seen_without_a_head(self) -> None:
        # Known limit of a plain hash chain: whoever rewrites every hash makes a valid chain.
        recs = chain(4)
        recs[1]["result"] = "denied"
        self.assertEqual(self.chain_codes(relink(recs)), [])

    def test_chain_through_a_broken_line(self) -> None:
        recs = chain(4)
        lines = dump(recs).splitlines()
        lines[1] = "not json"
        codes = self.all_problems("\n".join(lines) + "\n")
        self.assertIn("bad_json", codes)


class Hostile(Base):
    def test_nul_byte(self) -> None:
        text = dump(chain(2)).encode()
        self.assertIn(
            "nul", self.codes(self.parse(text.replace(b"note 1", b"no\x00te 1")).problems)
        )

    def test_bom(self) -> None:
        self.assertIn(
            "bom", self.codes(self.parse(b"\xef\xbb\xbf" + dump(chain(2)).encode()).problems)
        )

    def test_not_utf8(self) -> None:
        self.assertIn("bad_utf8", self.codes(self.parse(b'{"ts": "\xff\xfe"}\n').problems))

    def test_very_long_line(self) -> None:
        res = self.parse(b'{"a": "' + b"x" * (5 * 1024 * 1024) + b'"}\n' + dump(chain(1)).encode())
        self.assertEqual(self.codes(res.problems), ["long_line"])
        self.assertEqual(len(res.records), 1)

    def test_line_just_over_the_limit(self) -> None:
        res = self.parse(b"{" + b" " * aal.MAX_LINE + b"}\n")
        self.assertEqual(self.codes(res.problems), ["long_line"])

    def test_deep_nesting(self) -> None:
        res = self.parse('{"a": ' + "[" * 3000 + "]" * 3000 + "}\n")
        self.assertEqual(self.codes(res.problems), ["deep"])

    def test_nesting_inside_a_string_is_not_depth(self) -> None:
        self.assertEqual(aal._depth('{"a": "[[[[[[[[[["}'), 1)

    def test_repeated_keys(self) -> None:
        d = chain(1)[0]
        text = json.dumps(d)[:-1] + ', "result": "denied"}\n'
        res = self.parse(text)
        self.assertEqual(self.codes(res.problems), ["repeated_key"])
        self.assertEqual(res.records, [])

    def test_repeated_escaped_key(self) -> None:
        d = chain(1)[0]
        text = json.dumps(d)[:-1] + ', "\\u0072esult": "denied"}\n'
        self.assertEqual(self.codes(self.parse(text).problems), ["repeated_key"])

    def test_nan_and_infinity(self) -> None:
        for c in ("NaN", "Infinity", "-Infinity"):
            with self.subTest(alone=c):
                self.assertEqual(self.codes(self.parse(c + "\n").problems), ["bad_constant"])
            d = json.dumps(chain(1)[0])[:-1] + ', "risk": ' + c + "}\n"
            with self.subTest(c=c):
                self.assertIn("bad_constant", self.codes(self.parse(d).problems))

    def test_many_problems_are_capped(self) -> None:
        res = self.parse("x\n" * 5000)
        self.assertEqual(len(res.problems), aal.MAX_PROBLEMS)
        self.assertEqual(res.dropped, 5000 - aal.MAX_PROBLEMS)

    def test_random_hostile_lines_never_crash(self) -> None:
        rnd = random.Random(178)
        pieces = [
            "{",
            "}",
            "[",
            "]",
            '"',
            ":",
            ",",
            "\\",
            "\\\\",
            "ts",
            "hash",
            "\u202e",
            "\u200b",
            "\u0430",
            "\uff11",
            "1e999",
            "-",
            "gloxi",
            "\ud800",
            "null",
            "true",
            " ",
        ]
        for _ in range(400):
            text = "".join(rnd.choice(pieces) for _ in range(rnd.randint(0, 60)))
            p = self.log(text.encode("utf-8", "surrogatepass") + b"\n")
            res = aal.parse(p, now=NOW)
            aal.verify_chain(res.records)
            aal.summarize(res.records)
            aal.redact_check(res.records)
            for pr in res.problems:
                aal.format_problem(pr)

    def test_shown_escapes_control_and_bidi(self) -> None:
        s = aal.shown("a\u202eb\x1b[31m\nc")
        self.assertNotIn("\u202e", s)
        self.assertNotIn("\x1b", s)
        self.assertNotIn("\n", s)
        self.assertTrue(aal.shown("x" * 500).endswith("..."))

    def test_lone_surrogate_in_a_value(self) -> None:
        d = chain(1)[0]
        d["tool"] = "\ud800"
        res = self.parse(json.dumps(d).encode() + b"\n")
        aal.verify_chain(res.records)
        for pr in res.problems:
            aal.format_problem(pr)


class Summary(Base):
    def recs(self) -> list[aal.Record]:
        specs = [
            dict(risk="R0", result="ok"),
            dict(risk="R2", result="ok"),
            dict(risk="R3", result="undone", snapshot_id="snap-1"),
            dict(risk="R4", result="denied", actor="user"),
            dict(risk="R2", result="error", actor="agent:helper"),
            dict(risk="R2", result="undone"),
        ]
        out, prev = [], aal.GENESIS
        for i, s in enumerate(specs):
            d = make(i, prev, **s)
            out.append(d)
            prev = d["hash"]
        return self.parse(dump(out)).records

    def test_counts(self) -> None:
        s = aal.summarize(self.recs())
        self.assertEqual(s.count, 6)
        self.assertEqual(s.by_risk, {"R0": 1, "R1": 0, "R2": 3, "R3": 1, "R4": 1})
        self.assertEqual(s.by_result, {"ok": 2, "denied": 1, "error": 1, "undone": 2})
        self.assertEqual([u["line"] for u in s.undone], [3, 6])
        self.assertEqual(s.undone[0]["snapshot_id"], "snap-1")

    def test_since(self) -> None:
        s = aal.summarize(self.recs(), "2026-12-01T10:03:00Z")
        self.assertEqual(s.count, 3)
        self.assertEqual([u["line"] for u in s.undone], [6])

    def test_since_date_and_offset(self) -> None:
        self.assertEqual(aal.summarize(self.recs(), "2026-12-01").count, 6)
        self.assertEqual(aal.summarize(self.recs(), "2026-12-01T11:03:00+01:00").count, 3)
        self.assertEqual(aal.summarize(self.recs(), datetime(2026, 12, 2)).count, 0)

    def test_bad_since(self) -> None:
        for bad in ("yesterday", "2026-13-01", ""):
            with self.subTest(bad=bad), self.assertRaises(aal.LogError):
                aal.summarize(self.recs(), bad)

    def test_unusable_records_are_skipped(self) -> None:
        recs = chain(2)
        recs[1]["risk"] = "R9"
        s = aal.summarize(self.parse(dump(recs)).records)
        self.assertEqual((s.count, s.skipped), (1, 1))

    def test_summary_does_not_list_args(self) -> None:
        s = aal.summarize(self.recs())
        self.assertNotIn("args_summary", s.undone[0])


class Redact(Base):
    def kinds(self, text: str) -> list[str]:
        recs = self.parse(dump(chain(1, args_summary=text))).records
        return [f.kind for f in aal.redact_check(recs)]

    def test_clean_summaries(self) -> None:
        for text in (
            "read note 1",
            "opened a document",
            "",
            "moved 3 files to the trash",
            "path ~/ was not used".replace("~/ ", "home folder"),
            "id 12345",
        ):
            self.assertEqual(self.kinds(text), [], text)

    def test_home_paths(self) -> None:
        for text in (
            "read /home/example/notes.txt",
            "C:\\Users\\example\\a.txt",
            "/Users/example/a",
            "~/notes",
        ):
            self.assertIn("home", self.kinds(text), text)

    def test_home_path_hidden_by_lookalikes(self) -> None:
        self.assertIn("home", self.kinds("read /h\u043eme/example/notes.txt"))
        self.assertIn("home", self.kinds("read /\uff48ome/example/notes.txt"))
        self.assertIn("home", self.kinds("read /ho\u200bme/example/notes.txt"))

    def test_email(self) -> None:
        self.assertIn("email", self.kinds("sent to olena.k@example.org"))

    def test_hex_token(self) -> None:
        self.assertIn("hex", self.kinds("token " + "a1b2c3d4" * 4))
        self.assertNotIn("hex", self.kinds("token " + "a1b2c3d4" * 3 + "a1b2c3d"))

    def test_base64_token(self) -> None:
        kinds = self.kinds("key dGhpcyBpcyBhIGZha2UgdG9rZW4gMTIzNDU2Nzg5MA==")
        self.assertIn("base64", kinds)

    def test_long_words_are_not_tokens(self) -> None:
        self.assertEqual(self.kinds("Donaudampfschifffahrtsgesellschaftskapitaen"), [])
        self.assertEqual(self.kinds("b" * 20 + "-" + "c" * 20), [])

    def test_iban(self) -> None:
        self.assertIn("iban", self.kinds("transfer to " + IBAN_ES))
        self.assertIn("iban", self.kinds("transfer to ES91 " + "2100 0418 4502 0005 1332"))
        self.assertIn("iban", self.kinds("konto " + IBAN_DE))

    def test_iban_with_wrong_check_digits(self) -> None:
        self.assertNotIn("iban", self.kinds("transfer to ES9121000418450200051333"))

    def test_iban_check(self) -> None:
        self.assertTrue(aal.iban_ok(IBAN_ES))
        self.assertTrue(aal.iban_ok("UA21" + "3223130000026007233566001"))
        self.assertFalse(aal.iban_ok("ES0021000418450200051332"))
        self.assertFalse(aal.iban_ok("hello"))

    def test_hidden_characters_are_reported(self) -> None:
        self.assertIn("hidden", self.kinds("read\u202e notes"))

    def test_findings_carry_no_values(self) -> None:
        recs = self.parse(dump(chain(1, args_summary="mail olena.k@example.org"))).records
        f = aal.redact_check(recs)[0]
        self.assertNotIn("olena", repr(f))
        self.assertEqual(f.line, 1)

    def test_non_string_args_are_ignored(self) -> None:
        d = chain(1)[0]
        d["args_summary"] = {"x": "/home/example"}
        self.assertEqual(aal.redact_check(self.parse(json.dumps(d) + "\n").records), [])


class CommandLine(Base):
    def test_flag_off_by_default(self) -> None:
        p = self.log(dump(chain(2)))
        for env in ({}, {"VILNA_AGENT_ACTION_LOG": "0"}, {"VILNA_AGENT_ACTION_LOG": "maybe"}):
            code, _, err = self.run_cli("verify", str(p), env=env)
            self.assertEqual(code, 2)
            self.assertIn("switched off", err)

    def test_flag_values_on(self) -> None:
        p = self.log(dump(chain(2)))
        for v in ("1", "true", "YES", "on"):
            self.assertEqual(
                self.run_cli("verify", str(p), env={"VILNA_AGENT_ACTION_LOG": v})[0], 0
            )

    def test_verify_ok(self) -> None:
        code, out, err = self.run_cli("verify", str(self.log(dump(chain(3)))))
        self.assertEqual((code, err), (0, ""))
        self.assertIn("3 records: the log and its chain are in order.", out)

    def test_verify_broken(self) -> None:
        recs = chain(3)
        recs[1]["tool"] = "files.delete"
        code, out, err = self.run_cli("verify", str(self.log(dump(recs))))
        self.assertEqual(code, 1)
        self.assertIn("[changed]", err)

    def test_warnings_and_strict(self) -> None:
        recs = chain(3)
        recs[2] = make(2, recs[1]["hash"], ts="2026-12-01T09:00:00Z")
        p = str(self.log(dump(recs)))
        self.assertEqual(self.run_cli("verify", p)[0], 0)
        self.assertEqual(self.run_cli("verify", p, "--strict")[0], 1)

    def test_cannot_read_is_2(self) -> None:
        self.assertEqual(self.run_cli("verify", str(self.dir / "none.jsonl"))[0], 2)
        self.assertEqual(self.run_cli("verify", str(self.dir))[0], 2)

    def test_wrong_calls_are_2(self) -> None:
        p = str(self.log(dump(chain(1))))
        for args in (
            (),
            ("verify",),
            ("repair", p),
            ("summary", p, "--since", "soon"),
            ("verify", p, "--since", "2026-01-01"),
            ("verify", p, "--lang", "xx"),
        ):
            with self.subTest(args=args):
                self.assertEqual(self.run_cli(*args)[0], 2)

    def test_summary(self) -> None:
        recs = chain(3)
        prev = aal.GENESIS
        for i, kw in enumerate(({}, dict(result="undone", risk="R3"), {})):
            recs[i] = make(i, prev, **kw)
            prev = recs[i]["hash"]
        code, out, _ = self.run_cli("summary", str(self.log(dump(recs))))
        self.assertEqual(code, 0)
        self.assertIn("3 actions.", out)
        self.assertIn("Undone actions: 1", out)
        self.assertIn("line 2:", out)

    def test_summary_since(self) -> None:
        code, out, _ = self.run_cli(
            "summary", str(self.log(dump(chain(3)))), "--since", "2026-12-01T10:02:00Z"
        )
        self.assertEqual(code, 0)
        self.assertIn("1 actions since 2026-12-01T10:02:00Z.", out)

    def test_summary_reports_problems_too(self) -> None:
        recs = chain(3)
        recs[1]["tool"] = "x"
        code, _, err = self.run_cli("summary", str(self.log(dump(recs))))
        self.assertEqual(code, 1)
        self.assertIn("[changed]", err)

    def test_redact_check(self) -> None:
        p = str(self.log(dump(chain(2, args_summary="read /home/example/a.txt"))))
        code, out, err = self.run_cli("redact-check", p)
        self.assertEqual(code, 1)
        self.assertIn("a path in a home folder", err)
        self.assertNotIn("olena", out + err)
        code, out, _ = self.run_cli("redact-check", str(self.log(dump(chain(2)))))
        self.assertEqual(code, 0)
        self.assertIn("nothing private", out)

    def test_json_output(self) -> None:
        recs = chain(3)
        recs[1]["tool"] = "x"
        code, out, _ = self.run_cli("verify", str(self.log(dump(recs))), "--json")
        data = json.loads(out)
        self.assertEqual((code, data["exit"], data["errors"]), (1, 1, 1))
        self.assertEqual(data["problems"][0]["code"], "changed")
        _, out, _ = self.run_cli("summary", str(self.log(dump(chain(3)))), "--json")
        self.assertEqual(json.loads(out)["by_risk"]["R1"], 3)
        _, out, _ = self.run_cli(
            "redact-check", str(self.log(dump(chain(1, args_summary=IBAN_ES)))), "--json"
        )
        self.assertEqual(json.loads(out)["findings"][0]["kind"], "iban")

    def test_output_escapes_hostile_text(self) -> None:
        d = chain(1)[0]
        d["\u202eevil\x1b"] = 1
        code, out, err = self.run_cli("verify", str(self.log(json.dumps(d) + "\n")))
        self.assertEqual(code, 1)
        self.assertNotIn("\u202e", out + err)
        self.assertNotIn("\x1b", out + err)

    def test_cli_never_writes(self) -> None:
        p = self.log(dump(chain(3)))
        before = sorted((x.name, x.read_bytes()) for x in self.dir.iterdir())
        for cmd in ("verify", "summary", "redact-check"):
            self.run_cli(cmd, str(p))
        self.assertEqual(before, sorted((x.name, x.read_bytes()) for x in self.dir.iterdir()))

    def test_runs_as_a_process(self) -> None:
        p = self.log(dump(chain(2)))
        env = dict(os.environ, VILNA_AGENT_ACTION_LOG="1")
        r = subprocess.run(
            [sys.executable, str(TOOL), "verify", str(p)], capture_output=True, text=True, env=env
        )
        self.assertEqual(r.returncode, 0, r.stderr)
        env.pop("VILNA_AGENT_ACTION_LOG")
        r = subprocess.run(
            [sys.executable, str(TOOL), "verify", str(p)], capture_output=True, text=True, env=env
        )
        self.assertEqual(r.returncode, 2)
        r = subprocess.run(
            [sys.executable, str(TOOL), "--help"], capture_output=True, text=True, env=env
        )
        self.assertEqual(r.returncode, 0)


class Languages(Base):
    def test_fifteen_languages(self) -> None:
        self.assertEqual(tuple(aal.LANGUAGES), LANGS)
        self.assertEqual(len(set(LANGS)), 15)

    def test_every_language_is_accepted(self) -> None:
        p = str(self.log(dump(chain(2))))
        for lang in LANGS:
            with self.subTest(lang=lang):
                code, out, _ = self.run_cli("verify", p, "--lang", lang)
                self.assertEqual(code, 0)
                self.assertIn("2 records", out)

    def test_catalogue_translates_and_bad_translation_falls_back(self) -> None:
        import gettext
        import struct

        def mo(mapping: dict[str, str]) -> bytes:
            keys = sorted(mapping)
            ids = b"\x00".join(k.encode() for k in keys) + b"\x00"
            strs = b"\x00".join(mapping[k].encode() for k in keys) + b"\x00"
            n = len(keys)
            start = 7 * 4 + 16 * n
            o_ids, o_strs = [], []
            off = start
            for k in keys:
                b = k.encode()
                o_ids.append((len(b), off))
                off += len(b) + 1
            for k in keys:
                b = mapping[k].encode()
                o_strs.append((len(b), off))
                off += len(b) + 1
            out = struct.pack("<Iiiiiii", 0x950412DE, 0, n, 7 * 4, 7 * 4 + 8 * n, 0, 0)
            for ln, o in o_ids:
                out += struct.pack("<ii", ln, o)
            for ln, o in o_strs:
                out += struct.pack("<ii", ln, o)
            return out + ids + strs

        del gettext
        key = aal.M["verify_ok"]
        for lang, good in (("uk", "{count} записів"), ("es", "{count} registros")):
            d = self.dir / lang / "LC_MESSAGES"
            d.mkdir(parents=True)
            (d / f"{aal.DOMAIN}.mo").write_bytes(
                mo({"": "Content-Type: text/plain; charset=UTF-8\n", key: good})
            )
        p = str(self.log(dump(chain(2))))
        _, out, _ = self.run_cli("verify", p, "--lang", "uk", "--localedir", str(self.dir))
        self.assertIn("2 записів", out)
        _, out, _ = self.run_cli("verify", p, "--lang", "es", "--localedir", str(self.dir))
        self.assertIn("2 registros", out)
        d = self.dir / "pl" / "LC_MESSAGES"
        d.mkdir(parents=True)
        (d / f"{aal.DOMAIN}.mo").write_bytes(
            mo({"": "Content-Type: text/plain; charset=UTF-8\n", key: "{count} {evil}"})
        )
        _, out, _ = self.run_cli("verify", p, "--lang", "pl", "--localedir", str(self.dir))
        self.assertIn("2 records", out)

    def test_messages_in_every_language_format(self) -> None:
        # Placeholders are the same in every key use: formatting with shown values works.
        for key, text in aal.M.items():
            params = {name: 1 for name in aal._PLACEHOLDER.findall(text)}
            params = {k.strip("{}"): v for k, v in params.items()}
            with self.subTest(key=key):
                text.format(**params)

    def test_people_facing_strings_do_not_name_the_security_layer_by_its_old_name(self) -> None:
        for text in aal.M.values():
            self.assertNotIn("erkos", text)


if __name__ == "__main__":
    unittest.main()
