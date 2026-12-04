#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Tests for tools/tech_doc_index.py (unittest, standard library only)."""

from __future__ import annotations

import contextlib
import io
import stat
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))

import tech_doc_index as td  # noqa: E402

COMPLETE_UK = """\
# Опис продукту

Текст опису.

## Призначення

Для кого система.

## Версії програм, що впливають на відповідність

1.0.

## Фотографії або ілюстрації зовнішнього вигляду

Не застосовується як до чисто програмного виробу.

## Відомості для користувача та інструкції

Див. початок роботи.

# Проєктування, розробка і виробництво

Огляд.

## Архітектура системи

Компоненти.

## Обробка вразливостей

Політика.

## Виробничі процеси та моніторинг

Збірка образу.

# Оцінка ризиків кібербезпеки

Ризики.

# Строк підтримки

Як визначено строк.

# Гармонізовані стандарти

Перелік.

# Звіти випробувань відповідності

Протоколи.

# Декларація відповідності

Копія.

# SBOM

Перелік компонентів.
"""

COMPLETE_EN = """\
# General description of the product

Overview.

## Intended purpose

What it is for.

## Software versions affecting compliance

1.0.

## Photographs or illustrations of external features

Not a hardware product.

## User information and instructions

The getting-started guide.

# Design, development and production

Overview.

## System architecture

Components.

## Vulnerability handling processes

Policy.

## Production and monitoring processes

Image build.

# Cybersecurity risk assessment

Risks.

# Support period

How the period was chosen.

# Harmonised standards

The list.

# Conformity test reports

Protocols.

# EU declaration of conformity

A copy.

# Software bill of materials

The SBOM.
"""

COMPLETE_ES = """\
# Descripción general del producto

Resumen.

## Uso previsto

Para qué.

## Versiones de software

1.0.

## Fotografías o ilustraciones de las características externas

No aplica.

## Información para el usuario

La guía.

# Diseño, desarrollo y producción

Resumen.

## Arquitectura del sistema

Componentes.

## Gestión de vulnerabilidades

Política.

## Procesos de producción y monitorización

La imagen.

# Evaluación de los riesgos de ciberseguridad

Riesgos.

# Periodo de soporte

Cómo se eligió.

# Normas armonizadas

La lista.

# Informes de ensayo de conformidad

Protocolos.

# Declaración de conformidad

Una copia.

# Lista de materiales de software

El SBOM.
"""

NEAR_MISSES = """\
# Безпека / Security

Політика.

# Ліцензування

Текст.

# Документація

# Дизайн

# Дизайн Vilna: бриф

# Система і безпека

# 7. Ризики

Проектні ризики, не оцінка кіберризиків.

# 8. Tests and checks

# 8. Тести й перевірки

# 8. Pruebas y comprobaciones

# Getting started: build and run Gloxi 0.1 preview

# Перший запуск: зібрати й запустити Gloxi 0.1 preview
"""


def write_tree(root: Path, files: dict[str, str | bytes]) -> None:
    for rel, data in files.items():
        path = root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data if isinstance(data, bytes) else data.encode("utf-8"))


def build(files: dict[str, str | bytes]) -> td.Index:
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        write_tree(root, files)
        return td.build_index(root, list(files))


def warnings_of(report: td.Index) -> list[str]:
    return [str(p) for p in report.problems if p.warning]


def errors_of(report: td.Index) -> list[str]:
    return [str(p) for p in report.problems if not p.warning]


def points_missing(report: td.Index) -> list[str]:
    found = []
    for problem in report.problems:
        if not problem.warning:
            continue
        match = __import__("re").search(r"Annex VII point (\S+):", problem.message)
        if match:
            found.append(match.group(1).rstrip(":"))
    return found


def init_repo(files: dict[str, str | bytes]) -> tempfile.TemporaryDirectory[str]:
    tmp = tempfile.TemporaryDirectory()
    root = Path(tmp.name)
    write_tree(root, files)
    subprocess.run(["git", "init", "-q"], cwd=root, check=True)
    subprocess.run(["git", "add", "-A"], cwd=root, check=True)
    return tmp


def run_main(files: dict[str, str | bytes], argv: list[str]) -> tuple[int, str, str]:
    holder = init_repo(files)
    try:
        stdout = io.StringIO()
        stderr = io.StringIO()
        with (
            mock.patch.object(td, "ROOT", Path(holder.name)),
            contextlib.redirect_stdout(stdout),
            contextlib.redirect_stderr(stderr),
        ):
            code = td.main(argv)
        return code, stdout.getvalue(), stderr.getvalue()
    finally:
        holder.cleanup()


class CompleteIndex(unittest.TestCase):
    def test_a_complete_ukrainian_set_has_no_problems(self) -> None:
        report = build({"docs/tech.md": COMPLETE_UK})
        self.assertEqual(errors_of(report), [])
        self.assertEqual(warnings_of(report), [])
        for point in td.POINTS:
            self.assertTrue(report.documents(point), point)

    def test_a_complete_english_set_has_no_problems(self) -> None:
        report = build({"docs/tech.md": COMPLETE_EN})
        self.assertEqual(errors_of(report), [])
        self.assertEqual(warnings_of(report), [])
        for point in td.POINTS:
            self.assertTrue(report.documents(point), point)

    def test_a_complete_spanish_set_has_no_problems(self) -> None:
        report = build({"docs/tech.md": COMPLETE_ES})
        self.assertEqual(errors_of(report), [])
        self.assertEqual(warnings_of(report), [])

    def test_every_official_parent_point_is_defined(self) -> None:
        self.assertEqual(td.PARENTS, ("1", "2", "3", "4", "5", "6", "7", "8"))
        self.assertEqual(len({item.point for item in td.ITEMS}), len(td.ITEMS))

    def test_index_lists_path_line_and_title(self) -> None:
        text = td.format_index(build({"docs/tech.md": COMPLETE_UK}))
        self.assertIn('docs/tech.md:1 "Опис продукту"', text)
        self.assertIn('docs/tech.md:37 "Оцінка ризиків кібербезпеки"', text)
        self.assertIn("| 8 |", text)
        self.assertNotIn("## Missing items", text)


class MissingItems(unittest.TestCase):
    def test_an_empty_tree_warns_once_per_official_point(self) -> None:
        report = build({})
        self.assertEqual(errors_of(report), [])
        self.assertEqual(points_missing(report), list(td.PARENTS))
        for problem in report.problems:
            self.assertIn("Annex VII point ", problem.message)
            self.assertTrue(problem.warning)

    def test_a_missing_point_is_a_warning_with_its_number_not_an_error(self) -> None:
        text = COMPLETE_UK.replace("# Оцінка ризиків кібербезпеки\n\nРизики.\n", "")
        report = build({"docs/tech.md": text})
        self.assertEqual(errors_of(report), [])
        self.assertEqual(points_missing(report), ["3"])
        self.assertTrue(any("point 3:" in item for item in warnings_of(report)))

    def test_each_parent_point_can_be_missing_on_its_own(self) -> None:
        headings = {
            "1": "# Опис продукту\n",
            "2": "# Проєктування, розробка і виробництво\n",
            "3": "# Оцінка ризиків\n",
            "4": "# Строк підтримки\n",
            "5": "# Гармонізовані стандарти\n",
            "6": "# Звіти випробувань\n",
            "7": "# Декларація відповідності\n",
            "8": "# SBOM\n",
        }
        for point in headings:
            with self.subTest(point=point):
                files = {
                    f"docs/{other}.md": text for other, text in headings.items() if other != point
                }
                report = build(files)
                missing = points_missing(report)
                self.assertIn(point, missing, warnings_of(report))
                for other in td.PARENTS:
                    if other != point:
                        self.assertNotIn(other, missing, warnings_of(report))

    def test_partial_point_one_warns_about_missing_subpoints_only(self) -> None:
        report = build({"docs/desc.md": "# Опис продукту\n\n## Призначення\n"})
        missing = points_missing(report)
        self.assertNotIn("1", missing)
        self.assertIn("1(b)", missing)
        self.assertIn("1(c)", missing)
        self.assertIn("1(d)", missing)
        self.assertNotIn("1(a)", missing)
        self.assertIn("2", missing)
        self.assertNotIn("2(a)", missing)

    def test_partial_point_two_warns_about_missing_vulnerability_heading(self) -> None:
        report = build({"docs/design.md": "## Архітектура системи\n"})
        missing = points_missing(report)
        self.assertNotIn("2", missing)
        self.assertIn("2(b)", missing)
        self.assertIn("2(c)", missing)
        self.assertNotIn("2(a)", missing)
        self.assertTrue(any("point 2(b):" in item for item in warnings_of(report)))

    def test_warning_path_is_docs(self) -> None:
        report = build({})
        self.assertTrue(all(p.path == "docs/" for p in report.problems))
        self.assertTrue(
            all(str(p).startswith("docs/: warning: Annex VII point ") for p in report.problems)
        )

    def test_index_lists_a_dash_and_a_missing_section_when_a_point_is_absent(self) -> None:
        text = td.format_index(build({"docs/sbom.md": "# SBOM\n"}))
        self.assertIn("| 3 |", text)
        self.assertIn("| 8 |", text)
        self.assertIn('docs/sbom.md:1 "SBOM"', text)
        self.assertIn("## Missing items", text)
        self.assertIn("Annex VII point 3:", text)
        self.assertNotIn("Annex VII point 8:", text)


class HeadingRules(unittest.TestCase):
    def test_a_body_sentence_without_a_heading_does_not_count(self) -> None:
        report = build(
            {
                "docs/note.md": (
                    "The cybersecurity risk assessment is in another file.\n"
                    "The support period ends in 2031-12.\n"
                    "The SBOM is at docs/sbom.json.\n"
                )
            }
        )
        self.assertEqual(points_missing(report), list(td.PARENTS))

    def test_a_heading_inside_a_fenced_block_does_not_count(self) -> None:
        report = build(
            {
                "docs/note.md": (
                    "```markdown\n"
                    "# Оцінка ризиків кібербезпеки\n"
                    "# SBOM\n"
                    "# Декларація відповідності\n"
                    "```\n"
                )
            }
        )
        self.assertEqual(points_missing(report), list(td.PARENTS))

    def test_matching_is_case_insensitive(self) -> None:
        report = build({"docs/en.md": "# sbom\n\n# SUPPORT PERIOD\n"})
        self.assertTrue(report.documents("8"))
        self.assertTrue(report.documents("4"))

    def test_trailing_atx_hashes_and_an_attribute_are_stripped(self) -> None:
        report = build({"docs/en.md": "# SBOM {#sbom} #\n"})
        hits = report.documents("8")
        self.assertEqual(hits[0].title, "SBOM")

    def test_files_outside_the_search_roots_are_ignored(self) -> None:
        report = build(
            {
                "README.md": "# SBOM\n# Оцінка ризиків\n# Декларація відповідності\n",
                "sandro/docs/protocol.md": "# Support period\n",
                "tools/readme.md": "# Harmonised standards\n",
            }
        )
        self.assertEqual(points_missing(report), list(td.PARENTS))

    def test_licensing_and_security_headings_are_searched(self) -> None:
        report = build(
            {
                "SECURITY.md": "# Vulnerability handling processes\n",
                "LICENSING.md": "# EU declaration of conformity\n",
                "docs/period.md": "# Строк підтримки\n",
            }
        )
        self.assertTrue(report.documents("2(b)"))
        self.assertEqual(report.documents("2(b)")[0].path, "SECURITY.md")
        self.assertEqual(report.documents("7")[0].path, "LICENSING.md")
        self.assertEqual(report.documents("4")[0].path, "docs/period.md")

    def test_near_miss_headings_from_the_tree_do_not_count(self) -> None:
        report = build(
            {
                "SECURITY.md": "# Безпека / Security\n",
                "LICENSING.md": "# Ліцензування\n",
                "docs/README.md": "# Документація\n\n## Дизайн\n",
                "docs/design/brief.md": "# Дизайн Vilna: бриф\n",
                "docs/alpha-freeze.md": "# Система і безпека\n",
                "docs/roadmap.md": NEAR_MISSES,
                "docs/getting-started.md": (
                    "# Getting started: build and run Gloxi 0.1 preview\n\n## 8. Tests and checks\n"
                ),
                "docs/getting-started.uk.md": "# Перший запуск\n\n## 8. Тести й перевірки\n",
                "docs/getting-started.es.md": "## 8. Pruebas y comprobaciones\n",
            }
        )
        self.assertEqual(points_missing(report), list(td.PARENTS), warnings_of(report))

    def test_bare_risks_heading_is_not_a_risk_assessment(self) -> None:
        report = build({"docs/roadmap.md": "# 7. Ризики\n\nПроектний ризик.\n"})
        self.assertIn("3", points_missing(report))
        self.assertFalse(report.documents("3"))

    def test_otsinka_ryzykiv_matches_point_three(self) -> None:
        report = build({"docs/risks.md": "# Оцінка ризиків\n"})
        self.assertTrue(report.documents("3"))
        self.assertNotIn("3", points_missing(report))

    def test_several_documents_for_one_point_are_sorted_by_path_and_line(self) -> None:
        report = build(
            {
                "docs/b.md": "# SBOM\n\n# Software bill of materials\n",
                "docs/a.md": "intro\n\n## CycloneDX\n",
                "SECURITY.md": "# SPDX\n",
            }
        )
        rendered = [hit.render() for hit in report.documents("8")]
        self.assertEqual(
            rendered,
            [
                'SECURITY.md:1 "SPDX"',
                'docs/a.md:3 "CycloneDX"',
                'docs/b.md:1 "SBOM"',
                'docs/b.md:3 "Software bill of materials"',
            ],
        )

    def test_parent_row_includes_subpoint_hits(self) -> None:
        report = build({"docs/arch.md": "## Архітектура системи\n"})
        paths = [hit.path for hit in report.documents("2")]
        self.assertEqual(paths, ["docs/arch.md"])
        self.assertTrue(report.covered("2"))

    def test_index_is_deterministic(self) -> None:
        files = {"docs/z.md": "# SBOM\n", "docs/a.md": "# Строк підтримки\n"}
        first = td.format_index(build(files))
        second = td.format_index(build(files))
        self.assertEqual(first, second)
        self.assertLess(first.index("docs/a.md"), first.index("docs/z.md"))


class ReadErrors(unittest.TestCase):
    def test_a_non_utf8_security_file_is_an_error(self) -> None:
        report = build({"SECURITY.md": b"\xff\xfe# SBOM\n"})
        self.assertTrue(errors_of(report))
        self.assertTrue(
            any("SECURITY.md:" in item and "UTF-8" in item for item in errors_of(report))
        )

    def test_a_bom_is_an_error_for_licensing(self) -> None:
        report = build({"LICENSING.md": b"\xef\xbb\xbf# SBOM\n"})
        self.assertTrue(any("LICENSING.md:" in item for item in errors_of(report)))
        self.assertFalse(report.documents("8"))

    def test_an_unreadable_optional_doc_is_a_warning(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            path = root / "docs" / "broken.md"
            path.parent.mkdir(parents=True)
            path.write_text("# SBOM\n", encoding="utf-8")
            path.chmod(0)
            try:
                report = td.build_index(root, ["docs/broken.md"])
            finally:
                path.chmod(stat.S_IRUSR | stat.S_IWUSR)
        self.assertEqual(errors_of(report), [])
        self.assertTrue(any("docs/broken.md:" in item for item in warnings_of(report)))

    def test_a_file_larger_than_the_limit_is_not_read(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            path = root / "docs" / "huge.md"
            path.parent.mkdir(parents=True)
            path.write_bytes(b"# SBOM\n" + b"x" * (td.sd.MAX_DOC_BYTES + 1))
            report = td.build_index(root, ["docs/huge.md"])
        self.assertTrue(
            any("larger than" in item for item in warnings_of(report) + errors_of(report))
        )
        self.assertFalse(report.documents("8"))


class MainCli(unittest.TestCase):
    def test_help_exits_zero_and_prints_usage(self) -> None:
        stdout = io.StringIO()
        with contextlib.redirect_stdout(stdout):
            code = td.main(["--help"])
        self.assertEqual(code, 0)
        self.assertIn("tech_doc_index.py", stdout.getvalue())

    def test_a_bad_argument_exits_two(self) -> None:
        stderr = io.StringIO()
        with contextlib.redirect_stderr(stderr):
            code = td.main(["--unknown"])
        self.assertEqual(code, 2)
        self.assertIn("usage:", stderr.getvalue())

    def test_missing_output_path_value_is_a_bad_call(self) -> None:
        stderr = io.StringIO()
        with contextlib.redirect_stderr(stderr):
            code = td.main(["--output"])
        self.assertEqual(code, 2)

    def test_main_writes_the_index_and_allows_warnings(self) -> None:
        code, stdout, stderr = run_main({"docs/empty.md": "# Нотатки\n"}, [])
        self.assertEqual(code, 0)
        self.assertIn("# Technical documentation index", stdout)
        self.assertIn("Annex VII point 3:", stderr)
        self.assertIn("documentation files indexed:", stderr)
        self.assertIn("0 errors", stderr)

    def test_strict_fails_when_items_are_missing(self) -> None:
        code, _stdout, stderr = run_main({"docs/empty.md": "# Нотатки\n"}, ["--strict"])
        self.assertEqual(code, 1)
        self.assertIn("point 1:", stderr)

    def test_output_writes_a_file_and_keeps_stdout_for_the_summary(self) -> None:
        holder = init_repo({"docs/sbom.md": COMPLETE_UK})
        try:
            out = Path(holder.name) / "out" / "index.md"
            stdout = io.StringIO()
            stderr = io.StringIO()
            with (
                mock.patch.object(td, "ROOT", Path(holder.name)),
                contextlib.redirect_stdout(stdout),
                contextlib.redirect_stderr(stderr),
            ):
                code = td.main(["--output", str(out)])
            self.assertEqual(code, 0)
            text = out.read_text(encoding="utf-8")
            self.assertIn('docs/sbom.md:1 "Опис продукту"', text)
            self.assertIn("documentation files indexed:", stdout.getvalue())
            self.assertNotIn("# Technical documentation index", stdout.getvalue())
        finally:
            holder.cleanup()

    def test_check_accepts_a_matching_file(self) -> None:
        holder = init_repo({"docs/tech.md": COMPLETE_EN})
        try:
            root = Path(holder.name)
            generated = io.StringIO()
            with (
                mock.patch.object(td, "ROOT", root),
                contextlib.redirect_stdout(generated),
                contextlib.redirect_stderr(io.StringIO()),
            ):
                self.assertEqual(td.main([]), 0)
            path = root / "docs" / "tech-doc-index.md"
            # Drop the summary line that went to stderr; stdout is the index plus nothing else.
            path.write_text(generated.getvalue(), encoding="utf-8")
            stdout = io.StringIO()
            stderr = io.StringIO()
            with (
                mock.patch.object(td, "ROOT", root),
                contextlib.redirect_stdout(stdout),
                contextlib.redirect_stderr(stderr),
            ):
                code = td.main(["--check", "docs/tech-doc-index.md"])
            self.assertEqual(code, 0, stderr.getvalue())
        finally:
            holder.cleanup()

    def test_check_rejects_a_different_file(self) -> None:
        code, _stdout, stderr = run_main(
            {"docs/tech.md": COMPLETE_EN, "docs/tech-doc-index.md": "# stale\n"},
            ["--check", "docs/tech-doc-index.md"],
        )
        self.assertEqual(code, 1)
        self.assertIn("differs from the file", stderr)

    def test_check_of_a_missing_file_exits_one(self) -> None:
        code, _stdout, stderr = run_main(
            {"docs/tech.md": COMPLETE_EN},
            ["--check", "docs/missing-index.md"],
        )
        self.assertEqual(code, 1)
        self.assertIn("cannot read the file", stderr)

    def test_complete_docs_exit_zero_under_strict(self) -> None:
        code, stdout, stderr = run_main({"docs/tech.md": COMPLETE_EN}, ["--strict"])
        self.assertEqual(code, 0, stderr)
        self.assertIn("0 errors, 0 warnings", stderr)
        self.assertIn("| 7 |", stdout)

    def test_git_listing_failure_exits_two(self) -> None:
        stderr = io.StringIO()
        with (
            mock.patch.object(td.sd, "tracked_files", side_effect=OSError("no git")),
            contextlib.redirect_stderr(stderr),
        ):
            code = td.main([])
        self.assertEqual(code, 2)
        self.assertIn("git ls-files", stderr.getvalue())


class ImportsAndHelpers(unittest.TestCase):
    def test_source_paths_keep_docs_security_and_licensing_only(self) -> None:
        paths = td.source_paths(
            [
                "SECURITY.md",
                "LICENSING.md",
                "README.md",
                "docs/a.md",
                "docs/design/brief.md",
                "docs/roadmap.md",
                "docs/note.txt",
                r"docs\win.md",
                "image/docs/composition.md",
            ]
        )
        self.assertEqual(
            paths,
            [
                "LICENSING.md",
                "SECURITY.md",
                "docs/a.md",
                "docs/design/brief.md",
                "docs/roadmap.md",
                "docs/win.md",
            ],
        )

    def test_read_text_is_the_shared_helper(self) -> None:
        self.assertIs(td.sd.read_text, td.sd.read_text)
        self.assertEqual(td.sd.read_text.__module__, "check_security_docs")
        self.assertEqual(td.sd.tracked_files.__module__, "check_security_docs")
        self.assertEqual(td.sd.iter_unfenced.__module__, "check_security_docs")

    def test_support_period_uses_the_shared_keyword(self) -> None:
        item = td.ITEM_BY_POINT["4"]
        self.assertIs(item.pattern, td.sd.SUPPORT_KEYWORD)
        self.assertTrue(item.pattern.search("Строк підтримки"))
        self.assertTrue(item.pattern.search("Support period"))
        self.assertTrue(item.pattern.search("Periodo de soporte"))


class LanguageVariants(unittest.TestCase):
    def test_spanish_support_and_declaration_headings(self) -> None:
        report = build(
            {
                "docs/es.md": (
                    "# Período de soporte\n\n# Declaración de conformidad\n\n"
                    "# Evaluación de riesgos\n"
                )
            }
        )
        self.assertTrue(report.documents("4"))
        self.assertTrue(report.documents("7"))
        self.assertTrue(report.documents("3"))

    def test_cyclonedx_and_spdx_count_as_sbom(self) -> None:
        report = build({"docs/bom.md": "# CycloneDX 1.6\n"})
        self.assertTrue(report.documents("8"))
        report = build({"docs/bom.md": "# SPDX document\n"})
        self.assertTrue(report.documents("8"))

    def test_common_specifications_count_as_standards(self) -> None:
        report = build({"docs/std.md": "# Common specifications applied\n"})
        self.assertTrue(report.documents("5"))
        report = build({"docs/std.md": "# Спільні специфікації\n"})
        self.assertTrue(report.documents("5"))

    def test_coordinated_vulnerability_disclosure_counts_as_2b(self) -> None:
        report = build({"docs/cvd.md": "# Coordinated vulnerability disclosure policy\n"})
        self.assertTrue(report.documents("2(b)"))
        self.assertTrue(report.covered("2"))


if __name__ == "__main__":
    unittest.main()
