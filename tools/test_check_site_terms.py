#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Tests for tools/check_site_terms.py (names and tone in people-facing texts).

Each test writes a small tree in a temporary folder and checks it the way
``check_paths()`` / ``main()`` do. The checks cover the public name of the
security layer, marketing wording in all 15 Vilna languages, the usual
forms of the cloud product name, and the listing of in-scope files.

Run: python3 tools/test_check_site_terms.py
"""

from __future__ import annotations

import contextlib
import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.dont_write_bytecode = True
ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))

import check_site_terms as ct  # noqa: E402  (after sys.path.insert above)

I18N = "site/src/i18n"


def rules(problems: list[ct.Problem], *, warning: bool | None = None) -> list[str]:
    return [p.rule for p in problems if warning is None or p.warning == warning]


def check(
    files: dict[str, str | bytes],
    *,
    legacy: frozenset[tuple[str, str]] | None = frozenset(),
    max_bytes: int = ct.MAX_BYTES,
    report_unused_legacy: bool = False,
) -> list[ct.Problem]:
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        for rel, text in files.items():
            path = root / rel
            path.parent.mkdir(parents=True, exist_ok=True)
            if isinstance(text, bytes):
                path.write_bytes(text)
            else:
                path.write_text(text, encoding="utf-8")
        return ct.check_paths(
            root,
            sorted(files),
            legacy=ct.LEGACY if legacy is None else legacy,
            max_bytes=max_bytes,
            report_unused_legacy=report_unused_legacy,
        )


def md(name: str, body: str) -> dict[str, str]:
    return {name: body if body.endswith("\n") else body + "\n"}


class ScopeTests(unittest.TestCase):
    def test_site_src_readmes_and_docs_are_in_scope(self) -> None:
        for path in (
            "site/src/pages/home.html",
            "site/src/i18n/uk.json",
            "site/src/layout.html",
            "README.md",
            "README.uk.md",
            "gloxi/README.md",
            "docs/getting-started.md",
            "docs/design/brief.md",
            "docs/design/style/vilna.css",
        ):
            with self.subTest(path=path):
                self.assertTrue(ct.is_in_scope(path), path)

    def test_architecture_records_are_out_of_scope(self) -> None:
        for path in (
            "docs/adr/0009-languages.md",
            "docs/adr/README.md",
            "docs/adr/0005-gloxi-herkos-channel.md",
        ):
            with self.subTest(path=path):
                self.assertFalse(ct.is_in_scope(path), path)

    def test_scripts_and_pictures_under_docs_are_out_of_scope(self) -> None:
        for path in (
            "docs/design/icons/system/src/make_icons.py",
            "docs/design/icons/system/Vilna/symbolic/status/vilna-cloud-symbolic.svg",
            "docs/design/blavet/png/blavet-mark-dark-bg-128.png",
        ):
            with self.subTest(path=path):
                self.assertFalse(ct.is_in_scope(path), path)

    def test_windows_separators_are_accepted(self) -> None:
        self.assertTrue(ct.is_in_scope("site\\src\\i18n\\en.json"))
        self.assertFalse(ct.is_in_scope("docs\\adr\\README.md"))


class InternalNameTests(unittest.TestCase):
    def test_public_name_is_allowed(self) -> None:
        found = check(md("README.md", "Gloxi asks Sandro, and Sandro keeps a log.\n"))
        self.assertEqual(found, [])

    def test_internal_name_in_prose_is_an_error(self) -> None:
        found = check(md("README.md", "The security layer, Herkos, keeps a log.\n"))
        self.assertEqual(rules(found, warning=False), ["herkos"])
        self.assertIn("people-facing text uses “Herkos”", str(found[0]))
        self.assertIn("the public name of the security layer is Sandro", str(found[0]))
        self.assertTrue(str(found[0]).startswith("README.md: line 1: "))

    def test_lite_suffix_and_other_capitalisation_are_flagged(self) -> None:
        for text in ("Start Herkos-lite first.", "The HERKOS gate.", "without herkos running."):
            with self.subTest(text=text):
                found = check(md("docs/guide.md", text + "\n"))
                self.assertEqual(rules(found, warning=False), ["herkos"], text)

    def test_code_paths_and_file_links_are_allowed(self) -> None:
        body = "\n".join(
            [
                "See [`permissions.md`](../herkos/docs/permissions.md).",
                "The folder is [`herkos/`](herkos/).",
                "Config lives in `config/herkos/config.toml`.",
                "The daemon is herkosd and the unit is org.vilna.herkos.",
                "Read herkos.md for the crate layout.",
                '<a href="../herkos/README.md">source</a>',
                "",
            ]
        )
        found = check(md("docs/guide.md", body))
        self.assertEqual(found, [])

    def test_internal_name_next_to_an_allowed_path_is_still_flagged(self) -> None:
        body = "| [`herkos/`](herkos/) | Security layer. Herkos-lite (Python) for Gloxi 0.1 |\n"
        found = check(md("README.md", body))
        self.assertEqual(rules(found, warning=False), ["herkos"])
        self.assertIn("Herkos-lite", str(found[0]) or str(found))

    def test_each_occurrence_is_its_own_error(self) -> None:
        found = check(md("README.md", "Herkos one.\nSandro in between.\nHerkos two.\n"))
        self.assertEqual(rules(found), ["herkos", "herkos"])
        self.assertEqual([p.line for p in found], [1, 3])


class SandroCatalogTests(unittest.TestCase):
    def test_translation_keeps_sandro(self) -> None:
        found = check(
            {
                f"{I18N}/en.json": json.dumps({"p": "Gloxi asks Sandro."}) + "\n",
                f"{I18N}/uk.json": json.dumps({"p": "Gloxi питає Sandro."}) + "\n",
            }
        )
        self.assertEqual(found, [])

    def test_translation_without_sandro_is_an_error(self) -> None:
        found = check(
            {
                f"{I18N}/en.json": json.dumps({"p": "Gloxi asks Sandro."}) + "\n",
                f"{I18N}/uk.json": json.dumps({"p": "Gloxi питає шар безпеки."}) + "\n",
            }
        )
        self.assertEqual(rules(found, warning=False), ["sandro"])
        self.assertIn("p: the English string has Sandro, the translation does not", str(found[0]))

    def test_sandro_is_not_required_when_english_lacks_it(self) -> None:
        found = check(
            {
                f"{I18N}/en.json": json.dumps({"p": "A short page."}) + "\n",
                f"{I18N}/uk.json": json.dumps({"p": "Коротка сторінка."}) + "\n",
            }
        )
        self.assertEqual(found, [])

    def test_sandro_match_is_case_insensitive(self) -> None:
        found = check(
            {
                f"{I18N}/en.json": json.dumps({"p": "Ask SANDRO."}) + "\n",
                f"{I18N}/de.json": json.dumps({"p": "Fragen Sie sandro."}) + "\n",
            }
        )
        self.assertEqual(found, [])


class HypeListTests(unittest.TestCase):
    def test_fifteen_languages_are_listed(self) -> None:
        self.assertEqual(set(ct.LANGUAGES), set(ct.HYPE))
        self.assertEqual(len(ct.LANGUAGES), 15)

    def test_each_language_has_the_four_kinds_of_terms(self) -> None:
        kinds = ("revolutionary", "best", "rank", "guaranteed")
        for lang in ct.LANGUAGES:
            with self.subTest(lang=lang):
                groups = ct.HYPE[lang]
                self.assertEqual(set(groups), set(kinds))
                for kind in kinds:
                    self.assertTrue(groups[kind], f"{lang} {kind} is empty")

    def test_every_term_is_flagged(self) -> None:
        for lang, groups in ct.HYPE.items():
            for _kind, terms in groups.items():
                for term in terms:
                    with self.subTest(lang=lang, term=term):
                        found = check(md("docs/page.md", f"A line with {term} in it.\n"))
                        self.assertEqual(rules(found, warning=False), ["hype"], term)
                        self.assertIn(term, str(found[0]))

    def test_shared_rank_marks_are_flagged(self) -> None:
        for term in ct.SHARED_RANK:
            with self.subTest(term=term):
                found = check(md("docs/page.md", f"We are {term} in Europe.\n"))
                self.assertEqual(rules(found, warning=False), ["hype"], term)


class HypeBehaviourTests(unittest.TestCase):
    def test_ordinary_best_is_not_the_best(self) -> None:
        found = check(
            md(
                "site/src/i18n/en.json",
                json.dumps({"p": "Reports about packaged software are best sent to their authors."})
                + "\n",
            )
        )
        self.assertEqual(found, [])

    def test_the_best_is_flagged(self) -> None:
        found = check(md("docs/page.md", "Vilna is the best system for Europe.\n"))
        self.assertEqual(rules(found), ["hype"])
        self.assertIn("the best", str(found[0]))

    def test_markdown_headings_are_not_rank_marks(self) -> None:
        body = "# 1. First screen\n\n## 1. What you need\n\n### 1.1 Recap\n"
        found = check(md("docs/page.md", body))
        self.assertEqual(found, [])

    def test_hash_rank_in_running_text_is_flagged(self) -> None:
        found = check(md("docs/page.md", "This OS is #1 in Europe.\n"))
        self.assertEqual(rules(found), ["hype"])
        self.assertIn("#1", str(found[0]))

    def test_hex_colours_are_not_rank_marks(self) -> None:
        body = "\n".join(
            [
                "The night blue is `#1F345C` and the link is #1F5BE6.",
                "surface-2: #1D2E4C;",
                "",
            ]
        )
        found = check(md("docs/design/brief.md", body))
        self.assertEqual(found, [])

    def test_licence_guarantee_noun_is_allowed(self) -> None:
        for body in (
            "Vilna OS is provided as is, without guarantee, as the licences say.\n",
            "Aucune garantie. Les préversions servent aux tests.\n",
            "n'offre pas les garanties qu'il aura dans Vilna OS.\n",
        ):
            with self.subTest(body=body[:40]):
                found = check(md("docs/legal.md", body))
                self.assertEqual(found, [], body)

    def test_guaranteed_as_marketing_is_flagged(self) -> None:
        found = check(md("docs/page.md", "Privacy is guaranteed.\n"))
        self.assertEqual(rules(found), ["hype"])
        self.assertIn("guaranteed", str(found[0]))

    def test_heading_number_one_is_not_confused_with_no_dot_one(self) -> None:
        # "no. 1" is flagged; a numbered heading is not.
        found = check(md("docs/page.md", "## 1. Overview\n\nThis is no. 1 on the list.\n"))
        self.assertEqual(rules(found), ["hype"])
        self.assertEqual(found[0].line, 3)

    def test_longer_phrase_is_preferred_to_a_shorter_overlap(self) -> None:
        found = check(md("docs/page.md", "This is the best system.\n"))
        self.assertEqual(len(found), 1)
        self.assertIn("the best", str(found[0]))


class CloudNameTests(unittest.TestCase):
    def test_usual_english_and_ukrainian_forms_pass(self) -> None:
        for form in (
            "Vilna cloud",
            "Vilna clouds",
            "Vilna хмара",
            "Vilna хмари",
            "Vilna хмарі",
            "Vilna хмару",
            "Vilna хмарою",
            "Vilna хмаро",
            "Vilna хмарам",
            "Vilna хмарами",
            "Vilna хмарах",
            "Vilna хмар",
        ):
            with self.subTest(form=form):
                found = check(md("docs/page.md", f"Copies can go to {form} later.\n"))
                self.assertEqual(found, [], form)

    def test_unusual_spellings_are_flagged(self) -> None:
        for form in (
            "Vilna Cloud",
            "VilnaCloud",
            "Vilna-cloud",
            "хмара Vilna",
            "cloud Vilna",
            "Вільна хмара",
        ):
            with self.subTest(form=form):
                found = check(md("docs/page.md", f"Copies go to {form} in the EU.\n"))
                self.assertEqual(rules(found, warning=False), ["cloud"], form)
                self.assertIn("is not the usual form", str(found[0]))
                self.assertIn("Vilna cloud", str(found[0]))
                self.assertIn("Vilna хмара", str(found[0]))

    def test_icon_identifier_is_allowed(self) -> None:
        body = "The status icon is `vilna-cloud` in `symbolic/status`.\n"
        found = check(md("docs/design/icons/system/README.md", body))
        self.assertEqual(found, [])

    def test_generic_cloud_without_the_product_name_is_allowed(self) -> None:
        found = check(md("docs/page.md", "An optional cloud model, when the person turns it on.\n"))
        self.assertEqual(found, [])

    def test_narrow_spaces_still_count_as_the_usual_form(self) -> None:
        found = check(md("docs/page.md", "See Vilna\u00a0хмара in the window.\n"))
        self.assertEqual(found, [])


class LegacyTests(unittest.TestCase):
    def test_known_old_violation_becomes_a_warning(self) -> None:
        found = check(
            md("README.md", "The security layer, Herkos, keeps a log.\n"),
            legacy=frozenset({("README.md", "herkos")}),
        )
        self.assertEqual(rules(found, warning=True), ["herkos"])
        self.assertEqual(rules(found, warning=False), [])
        self.assertTrue(str(found[0]).startswith("README.md: line 1: warning: "))

    def test_unused_legacy_is_a_warning_on_a_full_scan(self) -> None:
        found = check(
            md("README.md", "Sandro keeps a log.\n"),
            legacy=frozenset({("README.md", "herkos")}),
            report_unused_legacy=True,
        )
        self.assertEqual(rules(found, warning=True), ["legacy"])
        self.assertIn("herkos is in LEGACY but not found: delete it", str(found[0]))

    def test_unused_legacy_is_silent_when_some_files_are_named(self) -> None:
        found = check(
            md("README.md", "Sandro keeps a log.\n"),
            legacy=frozenset({("README.md", "herkos")}),
            report_unused_legacy=False,
        )
        self.assertEqual(found, [])


class FileErrorTests(unittest.TestCase):
    def test_unreadable_file_is_an_error(self) -> None:
        found = ct.check_paths(Path("/tmp"), ["gone/README.md"], legacy=frozenset())
        self.assertEqual(rules(found, warning=False), ["read"])
        self.assertTrue(str(found[0]).startswith("gone/README.md: cannot read the file"))

    def test_non_utf8_is_an_error(self) -> None:
        found = check({"docs/page.md": "café".encode("latin-1")}, legacy=frozenset())
        self.assertEqual(rules(found), ["encoding"])
        self.assertIn("not valid UTF-8", str(found[0]))

    def test_byte_order_mark_is_a_warning_and_the_text_is_still_checked(self) -> None:
        data = "\ufeffSandro keeps a log.\n".encode("utf-8")
        found = check({"docs/page.md": data}, legacy=frozenset())
        self.assertEqual(rules(found, warning=True), ["bom"])
        self.assertEqual(rules(found, warning=False), [])

    def test_byte_order_mark_does_not_hide_an_error(self) -> None:
        data = "\ufeffHerkos keeps a log.\n".encode("utf-8")
        found = check({"docs/page.md": data}, legacy=frozenset())
        self.assertEqual(sorted(rules(found)), ["bom", "herkos"])

    def test_oversize_file_is_an_error_and_is_not_searched(self) -> None:
        found = check(
            md("docs/page.md", "Herkos is revolutionary, the best, and guaranteed.\n"),
            max_bytes=4,
            legacy=frozenset(),
        )
        self.assertEqual(rules(found), ["size"])
        self.assertIn("over the limit of 4", str(found[0]))

    @unittest.skipIf(os.name == "nt", "symlink permissions differ on Windows")
    def test_symbolic_link_is_not_read(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            target = root / "outside.md"
            target.write_text("Herkos keeps a log.\n", encoding="utf-8")
            link = root / "docs" / "page.md"
            link.parent.mkdir(parents=True)
            link.symlink_to(target)
            found = ct.check_paths(root, ["docs/page.md"], legacy=frozenset())
        self.assertEqual(rules(found), ["link"])
        self.assertIn("symbolic link is not read", str(found[0]))

    def test_invalid_i18n_json_is_an_error(self) -> None:
        found = check(
            {
                f"{I18N}/en.json": "{not json\n",
                f"{I18N}/uk.json": json.dumps({"p": "Sandro"}) + "\n",
            },
            legacy=frozenset(),
        )
        self.assertIn("json", rules(found, warning=False))
        self.assertTrue(any("not valid JSON" in str(p) for p in found))


class RunTests(unittest.TestCase):
    def run_main(
        self,
        files: dict[str, str],
        args: list[str],
        *,
        tracked: list[str] | None = None,
        init_git: bool = False,
    ) -> tuple[int, str, str]:
        out, err = io.StringIO(), io.StringIO()
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for rel, text in files.items():
                path = root / rel
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(text, encoding="utf-8")
            if init_git:
                subprocess.run(["git", "init", "-q"], cwd=root, check=True)
                subprocess.run(["git", "add", "."], cwd=root, check=True)
            names = tracked if tracked is not None else sorted(files)
            with (
                mock.patch.object(ct, "ROOT", root),
                mock.patch.object(ct, "LEGACY", frozenset()),
                contextlib.redirect_stdout(out),
                contextlib.redirect_stderr(err),
            ):
                if init_git:
                    code = ct.main(["--root", str(root), *args])
                else:
                    with mock.patch.object(ct, "tracked_files", return_value=names):
                        code = ct.main(args)
        return code, out.getvalue(), err.getvalue()

    def test_good_files_exit_0(self) -> None:
        files = md("README.md", "Gloxi asks Sandro. Copies can go to Vilna cloud later.\n")
        code, out, err = self.run_main(files, [])
        self.assertEqual((code, err), (0, ""))
        self.assertEqual(out.strip(), "1 files checked: 0 errors, 0 warnings")

    def test_warnings_alone_exit_0_and_are_marked(self) -> None:
        files = md("README.md", "The security layer, Herkos, keeps a log.\n")
        out, err = io.StringIO(), io.StringIO()
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "README.md").write_text(files["README.md"], encoding="utf-8")
            with (
                mock.patch.object(ct, "ROOT", root),
                mock.patch.object(ct, "LEGACY", frozenset({("README.md", "herkos")})),
                mock.patch.object(ct, "tracked_files", return_value=["README.md"]),
                contextlib.redirect_stdout(out),
                contextlib.redirect_stderr(err),
            ):
                code = ct.main([])
        self.assertEqual(code, 0)
        self.assertIn("README.md: line 1: warning:", err.getvalue())
        self.assertIn("0 errors, 1 warnings", out.getvalue())

    def test_an_error_exits_1_in_the_form_path_problem(self) -> None:
        files = md("docs/page.md", "Vilna is revolutionary.\n")
        code, out, err = self.run_main(files, [])
        self.assertEqual(code, 1)
        self.assertTrue(err.startswith("docs/page.md: line 1: marketing wording"), err)
        self.assertIn("1 errors, 0 warnings", out)

    def test_named_files_only(self) -> None:
        files = {
            "README.md": "Sandro keeps a log.\n",
            "docs/page.md": "Vilna is revolutionary.\n",
        }
        code, out, err = self.run_main(files, ["README.md"])
        self.assertEqual((code, err), (0, ""))
        self.assertIn("1 files checked", out)

    def test_windows_separators_in_arguments(self) -> None:
        files = {"docs/page.md": "Sandro keeps a log.\n"}
        code, out, err = self.run_main(files, ["docs\\page.md"])
        self.assertEqual((code, err), (0, ""))
        self.assertIn("1 files checked", out)

    def test_wrong_calls_exit_2(self) -> None:
        files = md("README.md", "Sandro\n")
        for args in (["--bad"], ["missing.md"], ["README.md", "nope.md"], ["--root"]):
            with self.subTest(args=args):
                self.assertEqual(self.run_main(files, args)[0], 2)
        self.assertEqual(self.run_main({}, [])[0], 2)

    def test_help_exits_0(self) -> None:
        code, _, err = self.run_main(md("README.md", "Sandro\n"), ["--help"])
        self.assertEqual(code, 0)
        self.assertIn("usage:", err)

    def test_git_failure_exits_2(self) -> None:
        err = io.StringIO()
        boom = subprocess.CalledProcessError(128, "git")
        with (
            mock.patch.object(ct, "tracked_files", side_effect=boom),
            contextlib.redirect_stderr(err),
        ):
            self.assertEqual(ct.main([]), 2)
        self.assertIn("cannot list files with git ls-files", err.getvalue())


@unittest.skipUnless(__import__("shutil").which("git"), "git is needed")
class GitTests(unittest.TestCase):
    def test_tracked_files_lists_only_people_facing_paths(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for rel in (
                "README.md",
                "gloxi/README.md",
                "docs/guide.md",
                "docs/adr/0009-languages.md",
                "docs/adr/README.md",
                "docs/design/src/make.py",
                "site/src/i18n/en.json",
                "site/src/pages/home.html",
                "site/public/index.html",
                "tools/check_site_terms.py",
                "untracked.md",
            ):
                path = root / rel
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text("Sandro\n", encoding="utf-8")
            subprocess.run(["git", "init", "-q"], cwd=root, check=True)
            subprocess.run(
                ["git", "add", "README.md", "gloxi", "docs", "site", "tools"],
                cwd=root,
                check=True,
            )
            self.assertEqual(
                ct.tracked_files(root),
                [
                    "README.md",
                    "docs/guide.md",
                    "gloxi/README.md",
                    "site/src/i18n/en.json",
                    "site/src/pages/home.html",
                ],
            )

    def test_main_with_root_uses_that_repository(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "README.md").write_text("Sandro keeps a log.\n", encoding="utf-8")
            subprocess.run(["git", "init", "-q"], cwd=root, check=True)
            subprocess.run(["git", "add", "README.md"], cwd=root, check=True)
            out, err = io.StringIO(), io.StringIO()
            with (
                mock.patch.object(ct, "LEGACY", frozenset()),
                contextlib.redirect_stdout(out),
                contextlib.redirect_stderr(err),
            ):
                code = ct.main(["--root", str(root)])
        self.assertEqual((code, err.getvalue()), (0, ""))
        self.assertIn("1 files checked: 0 errors, 0 warnings", out.getvalue())


class RepoTests(unittest.TestCase):
    def test_tracked_files_on_main_have_no_errors(self) -> None:
        tracked = ct.tracked_files(ROOT)
        self.assertTrue(tracked, "the repo has people-facing files")
        found = [str(p) for p in ct.check_paths(ROOT, tracked) if not p.warning]
        self.assertEqual(found, [])

    def test_legacy_entries_are_still_found_on_main(self) -> None:
        tracked = ct.tracked_files(ROOT)
        found = ct.check_paths(ROOT, tracked, report_unused_legacy=True)
        stale = [str(p) for p in found if p.rule == "legacy"]
        self.assertEqual(stale, [])
        self.assertEqual([p for p in found if not p.warning], [])


class MessageFormTests(unittest.TestCase):
    def test_message_is_path_line_problem(self) -> None:
        found = check(md("docs/page.md", "Vilna is revolutionary.\n"))
        self.assertEqual(len(found), 1)
        self.assertRegex(
            str(found[0]), r"^docs/page.md: line 1: marketing wording “.+” is not allowed$"
        )

    def test_line_number_follows_the_occurrence(self) -> None:
        found = check(md("docs/page.md", "Sandro.\nSandro.\nThis is №1 today.\n"))
        self.assertEqual(found[0].line, 3)


if __name__ == "__main__":
    unittest.main()
