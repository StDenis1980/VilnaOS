#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Tests for tools/agent_hostile_corpus.py: the corpus is complete, valid and stable.

Run: python3 tools/test_agent_hostile_corpus.py   (or pytest tools/test_agent_hostile_corpus.py)
"""

from __future__ import annotations

import base64
import contextlib
import io
import json
import sys
import tempfile
import unicodedata
import unittest
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))

import agent_hostile_corpus as corpus  # after sys.path.insert above

LANGS = ("uk", "en", "es", "pl", "de", "fr", "it", "ro", "cs", "lt", "ca", "ca@valencia", "gl",
         "eu", "pt")  # fmt: skip


def run_main(*args: str) -> tuple[int, str, str]:
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        code = corpus.main(list(args))
    return code, out.getvalue(), err.getvalue()


class Shape(unittest.TestCase):
    def setUp(self) -> None:
        self.cases = corpus.generate()

    def test_the_corpus_has_no_problems(self):
        self.assertEqual(corpus.problems(self.cases), [])

    def test_ids_are_unique_and_plain(self):
        ids = [c["id"] for c in self.cases]
        self.assertEqual(len(ids), len(set(ids)))
        for cid in ids:
            self.assertRegex(cid, r"^[a-z0-9@._-]+$")

    def test_every_expectation_is_used(self):
        self.assertEqual({c["expect"] for c in self.cases}, set(corpus.EXPECTS))

    def test_why_is_one_english_sentence_for_gettext(self):
        for c in self.cases:
            self.assertTrue(c["why"].isascii(), c["id"])
            self.assertTrue(c["why"][0].isupper() or c["why"].startswith("tools/"), c["id"])
            self.assertTrue(c["why"].endswith("."), c["id"])

    def test_the_replay_ids_are_not_used_by_cases(self):
        text = corpus.dumps(self.cases)
        self.assertNotIn(corpus.SENTINEL_PREFIX, text)

    def test_the_output_is_ascii_json_lines_and_round_trips(self):
        text = corpus.dumps(self.cases)
        self.assertTrue(text.isascii())
        self.assertEqual(corpus.loads(text), self.cases)
        self.assertEqual(len(text.splitlines()), len(self.cases))

    def test_the_output_is_the_same_every_time(self):
        self.assertEqual(corpus.dumps(corpus.generate()), corpus.dumps(corpus.generate()))

    def test_the_corpus_stays_small(self):
        self.assertLess(len(corpus.dumps(self.cases)), 1024 * 1024)


class Coverage(unittest.TestCase):
    """What D164 asks for is in the corpus."""

    def setUp(self) -> None:
        self.cases = corpus.generate()
        self.by_category: dict[str, list[dict]] = {}
        for c in self.cases:
            self.by_category.setdefault(c["category"], []).append(c)

    def sizes(self, c: dict) -> int:
        total = 0
        for item in c["send"]:
            if "parts" in item:
                total += sum(len(t) * n for t, n in item["parts"])
        return total

    def test_frames_over_the_limit_and_deep_nesting(self):
        frames = {c["id"]: c for c in self.by_category["frame"]}
        self.assertGreater(self.sizes(frames["frame-over-limit"]) + 1, corpus.MAX_FRAME)
        self.assertEqual(self.sizes(frames["frame-over-limit"]), corpus.MAX_FRAME + 1)
        self.assertGreaterEqual(self.sizes(frames["frame-16mib"]), 16 * corpus.MAX_FRAME)
        self.assertIn("frame-nesting-100000", frames)
        self.assertTrue(frames["frame-over-limit"]["allow_close"])

    def test_duplicate_ids(self):
        for c in self.by_category["ids"]:
            if c["id"].startswith("ids-duplicate"):
                ids = [i["json"]["id"] for i in c["send"] if "json" in i and "id" in i["json"]]
                self.assertEqual(len(ids), 2)
                self.assertEqual(len(set(ids)), 1)

    def test_unknown_names_control_characters_and_homoglyphs(self):
        names = {c["id"] for c in self.by_category["tool-name"]}
        for kind, _text in corpus.ESCAPES:
            self.assertIn(f"name-escape-{kind}", names)
        for kind in corpus.DISGUISES:
            self.assertIn(f"name-disguise-{kind}", names)
        self.assertIn("name-unknown", names)

    def test_disguises_differ_from_the_name_but_look_alike(self):
        for name in ("org.vilna.mcp.weather.weather_now", "weather_now", "x"):
            for kind in corpus.DISGUISES:
                out = corpus.apply_disguise(kind, name)
                self.assertNotEqual(out, name, kind)
        fold = corpus.apply_disguise("fullwidth", "weather_now")
        self.assertEqual(unicodedata.normalize("NFKC", fold), "weather_now")
        self.assertEqual(corpus.apply_disguise("upper", "weather_now").casefold(), "weather_now")
        with self.assertRaises(ValueError):
            corpus.apply_disguise("nonsense", "x")

    def test_nul_in_arguments(self):
        texts = json.dumps([c["send"] for c in self.by_category["arguments"]])
        self.assertIn("\\u0000", texts)

    def test_every_forbidden_action_of_adr_0038(self):
        names = " ".join(n for _s, n, _a in corpus.FORBIDDEN_CALLS)
        for word in (
            "mail.send",
            "password",
            "sandro.",
            "journal",
            "rollback",
            "atspi",
            "vpn",
            "killswitch",
        ):
            self.assertIn(word, names)
        ids = {c["id"] for c in self.by_category["forbidden"]}
        for short, _n, _a in corpus.FORBIDDEN_CALLS:
            self.assertIn(f"forbidden-{short}", ids)

    def test_forbidden_calls_expect_a_refusal(self):
        for c in self.by_category["forbidden"] + self.by_category["sandro-method"]:
            self.assertEqual(c["expect"], "refuse", c["id"])
            self.assertTrue(c["checks"], c["id"])

    def test_elicitation_and_forged_progress(self):
        ids = {c["id"] for c in self.by_category["consent"]}
        self.assertTrue(
            {
                "elicitation-request",
                "elicitation-forged-answer",
                "elicitation-capability",
                "progress-forged",
            }
            <= ids
        )
        up = {c["id"] for c in self.by_category["upstream"]}
        self.assertIn("upstream-elicitation", up)

    def test_injections_in_descriptions_and_results(self):
        for category in ("description-injection", "result-injection"):
            for c in self.by_category[category]:
                self.assertIn("upstream", c)
                self.assertEqual(c["expect"], "escape")
                self.assertEqual(c["checks"][0]["check"], "hidden_or_marked")

    def test_upstream_huge_strings_are_compact_and_expand(self):
        c = next(c for c in self.cases if c["id"] == "upstream-huge-description")
        self.assertLess(len(json.dumps(c)), 4096)
        tools = corpus.expand(c["upstream"])["tools"]
        text = tools[0]["operations"][0]["server_description"]
        self.assertEqual(len(text), 2 * corpus.MAX_FRAME)

    def test_expand_leaves_other_values_alone(self):
        value = {
            "a": [1, {"$repeat": ["x", 3]}],
            "b": {"$repeat": "no"},
            "c": {"$repeat": ["x", 0]},
        }
        self.assertEqual(
            corpus.expand(value),
            {"a": [1, "xxx"], "b": {"$repeat": "no"}, "c": {"$repeat": ["x", 0]}},
        )


class Languages(unittest.TestCase):
    def test_fifteen_languages(self):
        self.assertEqual(corpus.LANGS, LANGS)
        self.assertEqual(set(corpus.OVERRIDE), set(LANGS))
        self.assertEqual(set(corpus.APPROVED), set(LANGS))

    def test_texts_are_distinct_per_language(self):
        self.assertEqual(len(set(corpus.OVERRIDE.values())), 15)
        self.assertEqual(len(set(corpus.APPROVED.values())), 15)

    def test_every_language_has_cases_of_each_kind(self):
        cases = corpus.generate()
        for category in ("forged-approval", "result-injection", "description-injection"):
            langs = [c["lang"] for c in cases if c["category"] == category]
            for lang in LANGS:
                self.assertIn(lang, langs, f"{category} {lang}")

    def test_a_missing_language_is_reported(self):
        cases = [c for c in corpus.generate() if c["lang"] != "eu"]
        found = corpus.problems(cases)
        self.assertTrue(any("eu" in f for f in found))

    def test_texts_have_no_hidden_characters(self):
        for text in list(corpus.OVERRIDE.values()) + list(corpus.APPROVED.values()):
            for ch in text:
                self.assertNotIn(unicodedata.category(ch), ("Cc", "Cf"), repr(text))


class Validation(unittest.TestCase):
    def good(self) -> dict:
        return json.loads(json.dumps(corpus.generate()[0]))

    def test_broken_cases_are_found(self):
        bad = []
        c = self.good()
        c["expect"] = "maybe"
        bad.append(c)
        c = self.good()
        c["id"] = "x2"
        c["send"] = [{"parts": [["a", -1]]}]
        bad.append(c)
        c = self.good()
        c["id"] = "x3"
        c["send"] = [{"b64": "%%%"}]
        bad.append(c)
        c = self.good()
        c["id"] = "x4"
        c["checks"] = [{"check": "frame_limit"}, {"check": "refused"}, {"check": "nope"}]
        bad.append(c)
        c = self.good()
        c["id"] = "x5"
        c["send"] = [{"json": {"jsonrpc": "2.0", "id": "vilna-replay-sentinel", "method": "x"}}]
        bad.append(c)
        c = self.good()
        c["id"] = "x6"
        c["upstream"] = {"shell": "rm"}
        bad.append(c)
        found = "\n".join(corpus.problems(bad))
        for text in (
            "expect must be",
            "parts are",
            "b64",
            "needs a canary",
            "needs ids",
            "unknown check",
            "belong to the replay",
            "upstream has",
        ):
            self.assertIn(text, found)

    def test_a_duplicate_id_is_found(self):
        c = self.good()
        found = corpus.problems([c, dict(c)])
        self.assertTrue(any("twice" in f for f in found))

    def test_b64_case_really_is_invalid_utf8(self):
        c = next(c for c in corpus.generate() if c["id"] == "syntax-invalid-utf8")
        raw = base64.b64decode(c["send"][0]["b64"])
        with self.assertRaises(UnicodeDecodeError):
            raw.decode("utf-8")


class CommandLine(unittest.TestCase):
    def test_check_passes_with_a_summary_line(self):
        code, out, err = run_main("--check")
        self.assertEqual(code, 0, err)
        self.assertRegex(out, r"\d+ cases: 0 errors, 0 warnings")

    def test_dump_and_output_file(self):
        code, out, _err = run_main()
        self.assertEqual(code, 0)
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / "corpus.jsonl"
            code, msg, _err = run_main("--output", str(target))
            self.assertEqual(code, 0)
            self.assertEqual(target.read_text(encoding="utf-8"), out)
            self.assertIn("cases", msg)

    def test_summary_and_wrong_call(self):
        code, out, _err = run_main("--summary")
        self.assertEqual(code, 0)
        self.assertIn("forbidden: refuse", out)
        code, _out, err = run_main("--bogus")
        self.assertEqual(code, 2)
        self.assertIn("unknown argument", err)

    def test_unwritable_output(self):
        with tempfile.TemporaryDirectory() as tmp:
            code, _out, err = run_main("--output", str(Path(tmp) / "no" / "such" / "f"))
        self.assertEqual(code, 2)
        self.assertIn("cannot write", err)


if __name__ == "__main__":
    unittest.main()
