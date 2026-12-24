#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Tests for tools/honest_claims.py (D197). All texts are invented."""

from __future__ import annotations

import json
import os
import random
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

sys.dont_write_bytecode = True
TOOLS = Path(__file__).resolve().parent
sys.path.insert(0, str(TOOLS))

import honest_claims as hc  # noqa: E402

TOOL = TOOLS / "honest_claims.py"
BT = chr(96)
ON = {**os.environ, "VILNA_HONEST_CLAIMS": "1"}
OFF = {k: v for k, v in os.environ.items() if k != "VILNA_HONEST_CLAIMS"}


def rules(
    text: str, *, cloud: bool = True, site: bool = True, path: str = "site/a.md"
) -> list[str]:
    return [f.rule for f in hc.check_text(path, text, cloud_mode=cloud, site=site)]


class Claims(unittest.TestCase):
    def test_hc01_three_languages(self) -> None:
        for text in (
            "Vilna protects against everything.",
            "Вільна захищає від усього.",
            "Система захищає від всіх загроз.",
            "Vilna protege contra todo.",
        ):
            with self.subTest(text=text):
                self.assertIn("HC01", rules(text))

    def test_hc02_three_languages(self) -> None:
        for text in (
            "Vilna is 100 % safe.",
            "Vilna is 100% secure.",
            "Вільна на 100 % безпечна.",
            "Вільна безпечна на 100%.",
            "Vilna es 100 % segura.",
        ):
            with self.subTest(text=text):
                self.assertIn("HC02", rules(text))

    def test_hc02_other_percent_is_fine(self) -> None:
        self.assertNotIn("HC02", rules("The tests pass 100 % of the time, and it is safe."))
        self.assertNotIn("HC02", rules("Width 100%; height auto."))

    def test_hc03_without_explanation(self) -> None:
        for text in (
            "Gloxi is completely private.",
            "Gloxi повністю приватний.",
            "Es totalmente privado.",
        ):
            with self.subTest(text=text):
                self.assertIn("HC03", rules(text))

    def test_hc03_with_explanation(self) -> None:
        for text in (
            "Gloxi is completely private: your files never leave the computer.",
            "Gloxi повністю приватний — модель працює лише на вашому комп'ютері.",
            "Gloxi is completely private because the model runs locally.",
            "Es totalmente privado (el modelo funciona en tu ordenador).",
            "Gloxi is completely private, only the text you type is used.",
        ):
            with self.subTest(text=text):
                self.assertNotIn("HC03", rules(text))

    def test_hc04_fifteen_languages(self) -> None:
        for text in ("Vilna speaks 15 languages.", "Вільна має 15 мов.", "Vilna tiene 15 idiomas."):
            with self.subTest(text=text):
                self.assertIn("HC04", rules(text))

    def test_hc04_agreed_wording(self) -> None:
        for text in (
            "It speaks 10 languages today, and 15 soon.",
            "Зараз 10 мов, скоро буде 15.",
            "Hoy en 10 idiomas, pronto en 15.",
            "Soon 15 languages.",
        ):
            with self.subTest(text=text):
                self.assertNotIn("HC04", rules(text))

    def test_hc04_ten_is_current(self) -> None:
        self.assertNotIn("HC04", rules("Benchmarks in 10 languages."))

    def test_hc04_other_counts(self) -> None:
        self.assertIn("HC04", rules("Speech recognition, 25 languages."))
        self.assertIn("HC04", rules("Available in 12 мовах."))

    def test_hc04_status_table(self) -> None:
        table = (
            "| Language | Translation status |\n| --- | --- |\n| uk | 14 languages |\n"
            "| es | 15 idiomas |\n\nAfter the table: 15 languages.\n"
        )
        found = hc.check_text("docs/x.md", table, cloud_mode=True, site=False)
        self.assertEqual([(f.rule, f.line) for f in found], [("HC04", 6)])

    def test_hc04_other_table_is_not_status(self) -> None:
        table = "| Model | Languages |\n| --- | --- |\n| a | 15 languages |\n"
        self.assertIn("HC04", rules(table))

    def test_hc05_fastest(self) -> None:
        for text in (
            "Vilna is the fastest system.",
            "Вільна — найшвидша система.",
            "Gloxi es lo más rápido.",
        ):
            with self.subTest(text=text):
                self.assertIn("HC05", rules(text))

    def test_hc06_best(self) -> None:
        for text in (
            "Vilna is the best system.",
            "Вільна — найкраща система.",
            "Vilna es el mejor sistema.",
        ):
            with self.subTest(text=text):
                self.assertIn("HC06", rules(text))

    def test_superlative_about_others_in_docs(self) -> None:
        self.assertNotIn(
            "HC05", rules("Model A is the fastest of the three.", site=False, path="docs/a.md")
        )
        self.assertIn("HC05", rules("Model A is the fastest of the three.", site=True))
        self.assertIn("HC05", rules("Gloxi uses the fastest model.", site=False, path="docs/a.md"))

    def test_hc07_cloud(self) -> None:
        for text in (
            "Gloxi works without any data.",
            "Gloxi працює без жодних даних.",
            "Sin ningún dato.",
        ):
            with self.subTest(text=text):
                self.assertIn("HC07", rules(text, cloud=True))
                self.assertNotIn("HC07", rules(text, cloud=False))

    def test_hc07_plain_no_data_is_not_claim(self) -> None:
        self.assertNotIn("HC07", rules("Gloxi says that it has no data."))

    def test_hc08_certified(self) -> None:
        for text in ("Vilna is certified.", "Вільна сертифікована.", "Vilna está certificada."):
            with self.subTest(text=text):
                self.assertIn("HC08", rules(text))
        self.assertNotIn("HC08", rules("Certification of Vilna is planned."))
        for text in (
            "El certificado FNMT es un archivo.",
            "Entra sin certificado.",
            "Certificado digital.",
        ):
            with self.subTest(text=text):
                self.assertNotIn("HC08", rules(text))
        self.assertIn("HC08", rules("Vilna es un sistema certificado."))

    def test_hc09_compliance(self) -> None:
        for text in (
            "Vilna complies with the CRA.",
            "Gloxi відповідає вимогам AI Act.",
            "Vilna cumple con el EAA.",
            "Vilna is compliant with the European Accessibility Act.",
        ):
            with self.subTest(text=text):
                self.assertIn("HC09", rules(text))

    def test_hc09_planned(self) -> None:
        for text in (
            "Vilna plans to comply with the CRA.",
            "Відповідність CRA планується.",
            "Compliance with the AI Act is in progress.",
            "Vilna cumplirá el EAA; está previsto.",
        ):
            with self.subTest(text=text):
                self.assertNotIn("HC09", rules(text))

    def test_hc09_noun_is_not_claim(self) -> None:
        self.assertNotIn("HC09", rules("The cost of compliance (CRA, AI Act) is high."))

    def test_hc10_trade_marks(self) -> None:
        for text in ("Try Vilna Copilot today.", "Gloxi Siri answers.", "Use Cortana Vilna."):
            with self.subTest(text=text):
                self.assertIn("HC10", rules(text))

    def test_hc10_comparison_is_fine(self) -> None:
        self.assertNotIn("HC10", rules("Vilna has the same role as Windows or macOS."))
        self.assertNotIn("HC10", rules("Lumo вільна (GPL-3.0)."))
        self.assertNotIn("HC10", rules("The rule is " + BT + "vilna-windows" + BT + " here."))

    def test_quoted_phrase_is_a_mention(self) -> None:
        for text in (
            '"100 % safe" is not something to write.',
            "«Повністю приватно» тут лише згадка.",
            "“Certified” appears in the draft.",
        ):
            with self.subTest(text=text):
                self.assertEqual(rules(text), [])

    def test_json_quotes_are_not_a_quotation(self) -> None:
        text = json.dumps({"a": "100 % safe"}, ensure_ascii=False)
        self.assertIn("HC02", rules(text, path="site/en.json"))
        self.assertIn("HC08", rules('{"a": "Vilna is certified."}', path="site/en.json"))

    def test_inline_code_is_not_checked(self) -> None:
        text = "Write " + BT + "example: Vilna is 100 % safe" + BT + " never."
        self.assertEqual(rules(text), [])
        self.assertIn("HC02", rules("Write example: Vilna is 100 % safe never."))

    def test_link_targets_are_not_checked(self) -> None:
        self.assertEqual(rules("See [details](https://example.invalid/vilna-is-certified)."), [])
        self.assertEqual(
            rules('<a href="https://example.invalid/vilna-copilot">x</a>', path="site/a.html"), []
        )

    def test_negation_and_quotes(self) -> None:
        for text in (
            "No system protects against everything.",
            "Жодна система не захищає від усього.",
            "Vilna is not certified.",
            "Ningún sistema protege contra todo.",
            'Do not write "100 % safe".',
            "Не пишіть «повністю приватно».",
        ):
            with self.subTest(text=text):
                self.assertEqual(rules(text), [])

    def test_negation_in_previous_sentence_does_not_hide(self) -> None:
        self.assertIn("HC01", rules("It is not slow. Vilna protects against everything."))

    def test_code_fence_and_links(self) -> None:
        text = (
            "Text\n"
            + BT * 3
            + "\nVilna is 100 % safe\n"
            + BT * 3
            + "\nSee [x](https://example.invalid/the-best-vilna).\n"
        )
        self.assertEqual(rules(text), [])

    def test_every_rule_has_id_explanation_fix(self) -> None:
        for ident, rule in hc.RULES.items():
            self.assertEqual(ident, rule.ident)
            self.assertTrue(rule.title and rule.explanation and rule.fix)


class HostileText(unittest.TestCase):
    def test_cyrillic_lookalikes(self) -> None:
        self.assertIn("HC02", rules("Vilna is 100 % sаfe."))  # Cyrillic а
        self.assertIn("HC01", rules("Vilna рrotects against everything."))  # Cyrillic р

    def test_latin_lookalikes_in_ukrainian(self) -> None:
        self.assertIn("HC01", rules("Вільна зaхищає від усього."))  # Latin a

    def test_fullwidth(self) -> None:
        self.assertIn("HC02", rules("Vilna is １００ % safe."))

    def test_invisible_and_bidi(self) -> None:
        self.assertIn("HC02", rules("Vilna is 100 % sa\u200bfe."))
        self.assertIn("HC01", rules("Vilna protects\u202e against everything."))
        self.assertIn("HC03", rules("Gloxi is fully\u00ad private."))

    def test_combining_marks(self) -> None:
        self.assertIn("HC02", rules("Vilna is 100 % sa\u0301fe."))

    def test_nbsp_between_words(self) -> None:
        self.assertIn("HC01", rules("Vilna protects\u00a0against\u00a0everything."))

    def test_long_line(self) -> None:
        text = "word " * 400_000 + "Vilna is 100 % safe."
        start = time.monotonic()
        self.assertIn("HC02", rules(text))
        self.assertLess(time.monotonic() - start, 20)

    def test_long_line_of_spaces(self) -> None:
        text = "protects" + " " * 1_000_000 + "against everything"
        start = time.monotonic()
        rules(text)
        self.assertLess(time.monotonic() - start, 20)

    def test_many_openers(self) -> None:
        for unit in ("(", "[", "<a>", "<!--", '"', "\\", "$", "&amp;", "[a](", "*", "|"):
            text = unit * 100_000
            start = time.monotonic()
            rules(text)
            self.assertLess(time.monotonic() - start, 20, unit)

    def test_random_bytes_as_text(self) -> None:
        rnd = random.Random(197)
        alphabet = "abcXYZ мови íd<>[]()*|" + BT + "\"'\u200b\u202e%s{}\\\n.:-"
        for _ in range(60):
            text = "".join(rnd.choice(alphabet) for _ in range(rnd.randint(0, 400)))
            for f in hc.check_text("a.md", text, cloud_mode=True, site=True):
                self.assertIn(f.rule, hc.RULES)

    def test_line_numbers(self) -> None:
        found = hc.check_text(
            "a.md", "one\ntwo\n\u200bVilna is certified.\n", cloud_mode=False, site=True
        )
        self.assertEqual([f.line for f in found], [3])


class CommandLine(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp(prefix="hc197-"))
        (self.tmp / "site").mkdir()
        (self.tmp / "docs").mkdir()
        (self.tmp / "site" / "index.html").write_text(
            "<p>Hello from Vilna.</p>\n", encoding="utf-8"
        )
        (self.tmp / "README.md").write_text("Vilna speaks 10 languages today.\n", encoding="utf-8")
        (self.tmp / "docs" / "a.md").write_text("Notes.\n", encoding="utf-8")

    def tearDown(self) -> None:
        shutil.rmtree(self.tmp, ignore_errors=True)

    def run_tool(
        self, *args: str, env: dict[str, str] | None = None
    ) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [sys.executable, str(TOOL), "--root", str(self.tmp), *args],
            capture_output=True,
            text=True,
            env=ON if env is None else env,
            timeout=120,
            check=False,
        )

    def write(self, rel: str, text: str) -> None:
        (self.tmp / rel).write_text(text, encoding="utf-8")

    def test_clean_exit_0(self) -> None:
        r = self.run_tool("README.md", "site/index.html", "docs/a.md")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("3 files checked: 0 findings", r.stdout)

    def test_finding_exit_1(self) -> None:
        self.write("README.md", "Vilna is 100 % safe.\n")
        r = self.run_tool("README.md")
        self.assertEqual(r.returncode, 1)
        self.assertIn("README.md: line 1: HC02: 100 % safe:", r.stderr)
        self.assertIn("Fix:", r.stderr)

    def test_switched_off(self) -> None:
        r = self.run_tool("README.md", env=OFF)
        self.assertEqual(r.returncode, 2)
        self.assertIn("switched off", r.stderr)

    def test_help_and_rules_always(self) -> None:
        self.assertEqual(self.run_tool("--help", env=OFF).returncode, 0)
        r = self.run_tool("--list-rules", env=OFF)
        self.assertEqual(r.returncode, 0)
        for ident in hc.RULES:
            self.assertIn(ident + ":", r.stdout)

    def test_unknown_option(self) -> None:
        self.assertEqual(self.run_tool("--no-such").returncode, 2)

    def test_missing_file(self) -> None:
        self.assertEqual(self.run_tool("nope.md").returncode, 2)

    def test_folder_and_outside(self) -> None:
        self.assertEqual(self.run_tool("docs").returncode, 2)
        self.assertEqual(self.run_tool("../README.md").returncode, 2)
        self.assertEqual(self.run_tool("/etc/passwd").returncode, 2)

    def test_symlink_not_followed(self) -> None:
        os.symlink(self.tmp / "README.md", self.tmp / "link.md")
        self.assertEqual(self.run_tool("link.md").returncode, 2)
        os.symlink(self.tmp / "docs", self.tmp / "dlink")
        (self.tmp / "docs" / "b.md").write_text("x\n", encoding="utf-8")
        self.assertEqual(self.run_tool("dlink/b.md").returncode, 2)

    def test_fifo_does_not_block(self) -> None:
        os.mkfifo(self.tmp / "fifo.md")
        self.assertEqual(self.run_tool("fifo.md").returncode, 2)

    def test_too_big(self) -> None:
        (self.tmp / "big.md").write_bytes(b"a" * (hc.MAX_FILE_BYTES + 1))
        r = self.run_tool("big.md")
        self.assertEqual(r.returncode, 2)
        self.assertIn("larger than the limit", r.stderr)

    def test_nul_and_bad_utf8_are_findings(self) -> None:
        (self.tmp / "nul.md").write_bytes(b"Vilna\x00 is safe\n")
        (self.tmp / "bad.md").write_bytes(b"\xff\xfe Vilna\n")
        r = self.run_tool("nul.md", "bad.md")
        self.assertEqual(r.returncode, 1)
        self.assertEqual(r.stderr.count("HC00"), 2)

    def test_bom_is_skipped(self) -> None:
        (self.tmp / "bom.md").write_bytes(b"\xef\xbb\xbfVilna is certified.\n")
        r = self.run_tool("bom.md")
        self.assertEqual(r.returncode, 1)
        self.assertIn("line 1: HC08", r.stderr)

    def test_json_catalogue(self) -> None:
        (self.tmp / "site" / "en.json").write_text(
            json.dumps({"a": "Vilna is fully private."}), encoding="utf-8"
        )
        r = self.run_tool("site/en.json")
        self.assertEqual(r.returncode, 1)
        self.assertIn("HC03", r.stderr)

    def test_json_repeated_keys(self) -> None:
        (self.tmp / "site" / "en.json").write_text(
            '{"a": "x", "a": "Vilna is certified."}', encoding="utf-8"
        )
        r = self.run_tool("site/en.json")
        self.assertEqual(r.returncode, 1)
        self.assertIn("HC00", r.stderr)

    def test_json_broken(self) -> None:
        (self.tmp / "site" / "en.json").write_text('{"a": ', encoding="utf-8")
        r = self.run_tool("site/en.json")
        self.assertEqual(r.returncode, 1)
        self.assertIn("HC00", r.stderr)

    def test_json_depth_limit(self) -> None:
        (self.tmp / "site" / "deep.json").write_text("[" * 40 + "]" * 40, encoding="utf-8")
        self.assertEqual(self.run_tool("site/deep.json").returncode, 2)
        (self.tmp / "site" / "huge.json").write_text(
            "[" * 200_000 + "]" * 200_000, encoding="utf-8"
        )
        self.assertEqual(self.run_tool("site/huge.json").returncode, 2)
        (self.tmp / "site" / "ok.json").write_text("[" * 30 + "]" * 30, encoding="utf-8")
        self.assertEqual(self.run_tool("site/ok.json").returncode, 0)

    def test_markup_depth_limit(self) -> None:
        self.write("site/deep.html", "<div>" * 300)
        self.assertEqual(self.run_tool("site/deep.html").returncode, 2)
        self.write("site/ok.html", "<div>" * 100 + "</div>" * 100)
        self.assertEqual(self.run_tool("site/ok.html").returncode, 0)

    def test_cloud_mode_detection(self) -> None:
        self.write("README.md", "Gloxi keeps no data at all.\n")
        self.assertEqual(self.run_tool("README.md").returncode, 0)
        self.write("docs/a.md", "The Vilna cloud stores folders.\n")
        self.assertEqual(self.run_tool("README.md", "docs/a.md").returncode, 1)
        self.assertEqual(self.run_tool("--cloud-mode", "yes", "README.md").returncode, 1)
        self.assertEqual(
            self.run_tool("--cloud-mode", "no", "README.md", "docs/a.md").returncode, 0
        )

    def test_bom_is_not_part_of_the_text(self) -> None:
        (self.tmp / "bom2.json").write_bytes(
            b"\xef\xbb\xbf" + json.dumps({"a": "Vilna is certified."}).encode()
        )
        (self.tmp / "site" / "b.json").write_bytes(
            b"\xef\xbb\xbf" + json.dumps({"a": "Vilna is certified."}).encode()
        )
        r = self.run_tool("site/b.json")
        self.assertEqual(r.returncode, 1, r.stderr)
        self.assertIn("HC08", r.stderr)
        self.assertNotIn("HC00", r.stderr)

    def test_symlink_to_outside_folder(self) -> None:
        outside = Path(tempfile.mkdtemp(prefix="hc197-out-"))
        try:
            (outside / "c.md").write_text("Vilna is certified.\n", encoding="utf-8")
            os.symlink(outside, self.tmp / "out")
            self.assertEqual(self.run_tool("out/c.md").returncode, 2)
        finally:
            shutil.rmtree(outside, ignore_errors=True)

    def test_placeholder_check_directly(self) -> None:
        class Fake:
            def __init__(self, value: str) -> None:
                self.value = value

            def gettext(self, text: str) -> str:
                return self.value

        t = hc.Translator()
        t._t = Fake("{files} files")  # type: ignore[assignment]
        self.assertEqual(t(hc.M["summary"]), hc.M["summary"])
        t._t = Fake("{known} з {files} і {findings}")  # type: ignore[assignment]
        self.assertEqual(t(hc.M["summary"]), "{known} з {files} і {findings}")

    def test_json_output(self) -> None:
        self.write("README.md", "Vilna is certified.\n")
        r = self.run_tool("--json", "README.md")
        self.assertEqual(r.returncode, 1)
        data = json.loads(r.stdout)
        self.assertEqual(data["findings"][0]["rule"], "HC08")

    def test_hostile_output_is_escaped(self) -> None:
        self.write("README.md", "Vilna is 100 % sa\u200bfe \u202e end.\n")
        r = self.run_tool("README.md")
        self.assertEqual(r.returncode, 1)
        self.assertNotIn("\u202e", r.stderr)
        self.assertNotIn("\u200b", r.stderr)

    def test_baseline_roundtrip(self) -> None:
        self.write("README.md", "Vilna is certified.\nVilna is 100 % safe.\n")
        base = str(self.tmp / "base.json")
        r = self.run_tool("--baseline", base, "README.md")
        self.assertEqual(r.returncode, 0, r.stderr)
        data = json.loads(Path(base).read_text(encoding="utf-8"))
        self.assertEqual(len(data["entries"]), 2)
        r = self.run_tool("--baseline", base, "--check-baseline", "README.md")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("0 findings, 2 known", r.stdout)

    def test_baseline_new_finding(self) -> None:
        self.write("README.md", "Vilna is certified.\n")
        base = str(self.tmp / "base.json")
        self.run_tool("--baseline", base, "README.md")
        self.write(
            "README.md", "Intro.\n\nVilna is certified.\nVilna protects against everything.\n"
        )
        r = self.run_tool("--baseline", base, "--check-baseline", "README.md")
        self.assertEqual(r.returncode, 1)
        self.assertIn("HC01", r.stderr)
        self.assertNotIn("HC08", r.stderr)

    def test_baseline_counts_repeats(self) -> None:
        self.write("README.md", "Vilna is certified.\n")
        base = str(self.tmp / "base.json")
        self.run_tool("--baseline", base, "README.md")
        self.write("README.md", "Vilna is certified.\nVilna is certified.\n")
        r = self.run_tool("--baseline", base, "--check-baseline", "README.md")
        self.assertEqual(r.returncode, 1)

    def test_baseline_stale(self) -> None:
        self.write("README.md", "Vilna is certified.\n")
        base = str(self.tmp / "base.json")
        self.run_tool("--baseline", base, "README.md")
        self.write("README.md", "Vilna is fine.\n")
        r = self.run_tool("--baseline", base, "--check-baseline", "--show-known", "README.md")
        self.assertEqual(r.returncode, 0)
        self.assertIn("no longer match", r.stderr)

    def test_baseline_not_overwritten(self) -> None:
        base = str(self.tmp / "base.json")
        self.assertEqual(self.run_tool("--baseline", base, "README.md").returncode, 0)
        self.assertEqual(self.run_tool("--baseline", base, "README.md").returncode, 2)
        self.assertEqual(self.run_tool("--baseline", base, "--force", "README.md").returncode, 0)

    def test_baseline_bad(self) -> None:
        base = self.tmp / "base.json"
        self.assertEqual(
            self.run_tool("--baseline", str(base), "--check-baseline", "README.md").returncode, 2
        )
        fmt = "vilna-honest-claims-baseline/1"
        for body in (
            "{",
            "[]",
            '{"format": "x", "entries": []}',
            '{"format": "' + fmt + '", "entries": [{"path": "a"}]}',
            '{"format": "' + fmt + '", "format": "' + fmt + '", "entries": []}',
            '{"format": "' + fmt + '", "entries": [{"path": "a", "rule": "HC99",'
            ' "text": "x", "count": 1}]}',
            '{"format": "' + fmt + '", "entries": [{"path": "a", "rule": "HC01",'
            ' "text": "x", "count": true}]}',
        ):
            with self.subTest(body=body):
                base.write_text(body, encoding="utf-8")
                self.assertEqual(
                    self.run_tool(
                        "--baseline", str(base), "--check-baseline", "README.md"
                    ).returncode,
                    2,
                )
        base.write_bytes(b"x" * (hc.MAX_BASELINE_BYTES + 1))
        self.assertEqual(
            self.run_tool("--baseline", str(base), "--check-baseline", "README.md").returncode, 2
        )

    def test_check_baseline_needs_baseline(self) -> None:
        self.assertEqual(self.run_tool("--check-baseline", "README.md").returncode, 2)

    def test_bad_lang(self) -> None:
        self.assertEqual(self.run_tool("--lang", "../x", "README.md").returncode, 2)
        self.assertEqual(self.run_tool("--lang", "uk", "README.md").returncode, 0)

    def test_translation_with_wrong_placeholders_is_ignored(self) -> None:
        t = hc.Translator()
        self.assertEqual(t("{files} files"), "{files} files")


class Repository(unittest.TestCase):
    def test_scope(self) -> None:
        for rel, want in (
            ("site/src/pages/home.html", True),
            ("site/src/i18n/uk.json", True),
            ("site/public/assets/site.css", False),
            ("README.md", True),
            ("gloxi/README.md", True),
            ("docs/roadmap.md", True),
            ("docs/adr/0009-languages.md", False),
            ("docs/adr/README.md", True),
            ("tools/x.md", False),
        ):
            with self.subTest(rel=rel):
                self.assertEqual(hc.is_in_scope(rel), want)

    def test_real_repository_runs(self) -> None:
        root = TOOLS.parent
        if not (root / ".git").exists():
            self.skipTest("not a git checkout")
        r = subprocess.run(
            [sys.executable, str(TOOL)],
            capture_output=True,
            text=True,
            env=ON,
            timeout=300,
            check=False,
        )
        self.assertIn(r.returncode, (0, 1), r.stderr)
        self.assertIn("files checked", r.stdout)


if __name__ == "__main__":
    unittest.main()
