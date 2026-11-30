#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Build a Markdown index of technical documentation for the Cyber Resilience Act.

The tool looks at the headings of tracked Markdown in ``docs/``, ``SECURITY.md``
and ``LICENSING.md``, and maps them to the items of Annex VII of Regulation
(EU) 2024/2847 (the technical documentation referred to in Article 31). The
eight official points are: a general description of the product, the design,
development, production and vulnerability-handling processes, a cybersecurity
risk assessment, the information used to determine the support period,
harmonised standards or other solutions, conformity test reports, a copy of
the EU declaration of conformity, and the software bill of materials.

A heading matches an item when its title fits that item's pattern (Ukrainian,
English or Spanish). The body of a section is not searched: that work already
belongs to ``check_security_docs.py``, whose helpers this tool imports. A
heading inside fenced code does not count. The index lists every matching
path, line and title; a missing official point is a warning that names the
point number. Sub-points 1(a)–1(d) and 2(a)–2(c) are listed in the index, and
are warned about only when the parent point is partly covered.

The references are the author's reading of the Regulation and are not legal
advice. Only ``git ls-files`` is run; nothing else is executed, nothing is
read from the network, and nothing is written unless ``--output`` is given.

Run: python3 tools/tech_doc_index.py [--output FILE] [--check FILE] [--strict]
``--output`` writes the Markdown index; without it the index goes to stdout.
``--check`` compares the generated index with a file (exit 1 if they differ).
``--strict`` makes missing-item warnings fail the run too.
Exit code: 0 all good (warnings allowed), 1 problems found, 2 wrong call.
"""

from __future__ import annotations

import os
import re
import subprocess
import sys
from collections.abc import Sequence
from dataclasses import dataclass, field
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))

import check_security_docs as sd  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent

SECURITY = sd.SECURITY
LICENSING = "LICENSING.md"
USAGE = "usage: python3 tools/tech_doc_index.py [--output FILE] [--check FILE] [--strict]"

# A heading attribute block ({#id}) or closing ATX hashes, stripped before matching.
ATTR = re.compile(r"\s*\{#[^}]+\}")
TRAILING_HASHES = re.compile(r"\s+#+\s*$")


def rx(*parts: str) -> re.Pattern[str]:
    return re.compile("|".join(f"(?:{p})" for p in parts), re.IGNORECASE)


@dataclass(frozen=True)
class Item:
    point: str
    title: str
    summary: str
    pattern: re.Pattern[str]


# Official Annex VII points and the sub-points named in 1 and 2.
# Patterns match a heading title only, in Ukrainian, English or Spanish.
ITEMS: tuple[Item, ...] = (
    Item(
        "1",
        "General description of the product (опис)",
        "the general description of the product",
        rx(
            r"general description",
            r"загальн\w* опис",
            r"descripci[oó]n general",
            r"product description",
            r"опис продукт",
            r"опис вироб",
            r"descripci[oó]n del producto",
        ),
    ),
    Item(
        "1(a)",
        "Intended purpose",
        "the intended purpose",
        rx(
            r"intended (?:purpose|use)",
            r"призначенн",
            r"(?:finalidad|prop[oó]sito|uso) previsto",
        ),
    ),
    Item(
        "1(b)",
        "Software versions affecting compliance",
        "the software versions that affect compliance",
        rx(
            r"versions? of software",
            r"software versions?",
            r"версі\w+ програм",
            r"versiones de software",
        ),
    ),
    Item(
        "1(c)",
        "Hardware photographs or illustrations",
        "photographs or illustrations of the hardware product (Annex VII 1(c) "
        "applies where the product is a hardware product)",
        rx(
            r"photographs? or illustrations?",
            r"фотограф\w* або ілюстраці",
            r"ілюстраці\w+ (?:зовнішн|внутрішн)",
            r"зовнішн\w+ (?:вигляд|ознак|рис)",
            r"internal layout",
            r"внутрішн\w+ (?:компонуван|розташуван|план)",
            r"fotograf[ií]as? o ilustraciones?",
        ),
    ),
    Item(
        "1(d)",
        "User information and instructions (Annex II)",
        "user information and instructions as set out in Annex II",
        rx(
            r"user (?:information|instructions)",
            r"відомост\w* для користувач",
            r"інструкці\w* (?:для )?користувач",
            r"informaci[oó]n para el usuario",
            r"instrucciones (?:para el usuario|de uso)",
            r"annex II",
            r"додаток II",
            r"anexo II",
        ),
    ),
    Item(
        "2",
        "Design, development, production and vulnerability handling (проєктування)",
        "the design, development, production and vulnerability-handling processes",
        rx(
            r"design, development and production",
            r"про[еє]ктування.{0,40}(?:розробк|виробництв)",
            r"dise[nñ]o, desarrollo y producci[oó]n",
        ),
    ),
    Item(
        "2(a)",
        "Design and development, system architecture",
        "the design and development of the product, or the system architecture",
        rx(
            r"system architecture",
            r"архітектур\w* систем",
            r"arquitectura del sistema",
            r"design and development",
            r"про[еє]ктування(?:\s+(?:та|і)\s+розробк)?",
            r"dise[nñ]o y desarrollo",
        ),
    ),
    Item(
        "2(b)",
        "Vulnerability handling processes (вразливості)",
        "the vulnerability-handling processes",
        rx(
            r"vulnerability handling",
            r"обробк\w* вразливост",
            r"gesti[oó]n de vulnerabilidades",
            r"coordinated vulnerability disclosure",
            r"політик\w* розкритт\w* вразливост",
            r"розкритт\w* вразливост",
            r"divulgaci[oó]n (?:coordinada )?de vulnerabilidades",
            r"\bcvd\b",
        ),
    ),
    Item(
        "2(c)",
        "Production and monitoring processes",
        "the production and monitoring processes",
        rx(
            r"production and monitoring",
            r"виробнич\w* процес",
            r"процес\w* моніторинг",
            r"production process(?:es)?",
            r"monitoring process(?:es)?",
            r"procesos de producci[oó]n",
            r"procesos de monitor",
        ),
    ),
    Item(
        "3",
        "Cybersecurity risk assessment (оцінка ризиків)",
        "the cybersecurity risk assessment",
        rx(
            r"cybersecurity risk assessment",
            r"assessment of (?:the )?cybersecurity risks",
            r"оцінка (?:кібер(?:безпеков\w* )?ризиків|ризиків кібербезпеки|кіберризиків)",
            r"оцінка ризиків",
            r"evaluaci[oó]n de (?:los )?riesgos(?: de ciberseguridad)?",
        ),
    ),
    Item(
        "4",
        "Information used to determine the support period (строк підтримки)",
        "the information used to determine the support period",
        sd.SUPPORT_KEYWORD,
    ),
    Item(
        "5",
        "Harmonised standards, common specifications or other solutions (стандарти)",
        "the harmonised standards, common specifications or other solutions adopted",
        rx(
            r"harmoni[sz]ed standards?",
            r"гармонізован\w* стандарт",
            r"normas? armonizadas?",
            r"common specifications?",
            r"спільн\w* специфікаці",
            r"especificaciones comunes",
            r"certification schemes?",
            r"схем\w* сертифікац",
            r"(?:standard|стандарт|norma)\w*.{0,40}(?:\bcra\b|кібер|cyber|відповідн|conformit)",
            r"(?:\bcra\b|кібер|cyber|відповідн|conformit).{0,40}(?:standard|стандарт|norma)",
        ),
    ),
    Item(
        "6",
        "Conformity test reports",
        "the reports of the tests carried out to verify conformity",
        rx(
            r"conformity test",
            r"reports? of the tests",
            r"test reports?",
            r"звіт\w* (?:про )?випробуван",
            r"звіт\w* відповідност",
            r"informes? de ensayo",
            r"informes? de (?:prueba|ensayo) de conformidad",
        ),
    ),
    Item(
        "7",
        "EU declaration of conformity (декларація)",
        "a copy of the EU declaration of conformity",
        rx(
            r"(?:eu |єс )?declaration of conformity",
            r"деклараці\w* (?:відповідності|єс)",
            r"declaraci[oó]n de conformidad",
        ),
    ),
    Item(
        "8",
        "Software bill of materials (SBOM)",
        "the software bill of materials (SBOM)",
        rx(
            r"\bsboms?\b",
            r"software bill of materials",
            r"перелік\w* компонент",
            r"lista de materiales de software",
            r"\bcyclonedx\b",
            r"\bspdx\b",
        ),
    ),
)
ITEM_BY_POINT = {item.point: item for item in ITEMS}
POINTS = tuple(item.point for item in ITEMS)
PARENTS = ("1", "2", "3", "4", "5", "6", "7", "8")
SUBPOINTS: dict[str, tuple[str, ...]] = {
    "1": ("1(a)", "1(b)", "1(c)", "1(d)"),
    "2": ("2(a)", "2(b)", "2(c)"),
}

INDEX_INTRO = """\
# Technical documentation index (CRA Annex VII)

Generated from headings in `docs/`, `SECURITY.md` and `LICENSING.md`.
This index is a finding aid for the technical documentation referred to in
Article 31 and Annex VII of Regulation (EU) 2024/2847. It is not legal advice
and it is not the technical documentation itself.

| Point | Topic | Documents |
| --- | --- | --- |
"""


@dataclass(frozen=True)
class Hit:
    path: str
    line: int
    title: str

    def render(self) -> str:
        return f'{self.path}:{self.line} "{self.title}"'


@dataclass
class Index:
    hits: dict[str, list[Hit]] = field(default_factory=dict)
    problems: list[sd.Problem] = field(default_factory=list)
    scanned: int = 0

    def documents(self, point: str) -> list[Hit]:
        found = list(self.hits.get(point, ()))
        seen = {(hit.path, hit.line) for hit in found}
        for sub in SUBPOINTS.get(point, ()):
            for hit in self.hits.get(sub, ()):
                key = (hit.path, hit.line)
                if key not in seen:
                    seen.add(key)
                    found.append(hit)
        return sorted(found, key=lambda hit: (hit.path, hit.line, hit.title))

    def covered(self, point: str) -> bool:
        if self.hits.get(point):
            return True
        return any(self.hits.get(sub) for sub in SUBPOINTS.get(point, ()))


def heading_title(line: str) -> str | None:
    if not sd.HEADING.match(line):
        return None
    title = line.strip().lstrip("#").strip()
    title = ATTR.sub("", title)
    title = TRAILING_HASHES.sub("", title)
    title = title.strip()
    return title or None


def iter_headings(path: str, text: str) -> list[Hit]:
    found: list[Hit] = []
    for index, line in sd.iter_unfenced(text):
        title = heading_title(line)
        if title is not None:
            found.append(Hit(path, index, title))
    return found


def source_paths(tracked: Sequence[str]) -> list[str]:
    paths = []
    for rel in sorted({p.replace("\\", "/") for p in tracked}):
        if rel in (SECURITY, LICENSING) or (rel.startswith("docs/") and rel.endswith(".md")):
            paths.append(rel)
    return paths


def match_heading(title: str, item: Item) -> bool:
    return bool(item.pattern.search(title))


def build_index(root: Path, tracked: Sequence[str]) -> Index:
    report = Index(hits={item.point: [] for item in ITEMS})
    paths = source_paths(tracked)
    report.scanned = len(paths)
    for rel in paths:
        text, failure = sd.read_text(root, rel)
        if text is None:
            report.problems.append(
                sd.Problem(
                    rel,
                    failure or "cannot read the file",
                    warning=rel not in (SECURITY, LICENSING),
                )
            )
            continue
        for hit in iter_headings(rel, text):
            for item in ITEMS:
                if match_heading(hit.title, item):
                    report.hits[item.point].append(hit)
    for point in PARENTS:
        if report.covered(point):
            for sub in SUBPOINTS.get(point, ()):
                if not report.hits[sub]:
                    item = ITEM_BY_POINT[sub]
                    report.problems.append(
                        sd.Problem(
                            "docs/",
                            f"Annex VII point {sub}: no document heading for {item.summary}",
                            warning=True,
                        )
                    )
            continue
        item = ITEM_BY_POINT[point]
        report.problems.append(
            sd.Problem(
                "docs/",
                f"Annex VII point {point}: no document heading for {item.summary}",
                warning=True,
            )
        )
    return report


def format_index(report: Index) -> str:
    rows = []
    for item in ITEMS:
        docs = report.documents(item.point)
        cell = "; ".join(hit.render() for hit in docs) if docs else "—"
        rows.append(f"| {item.point} | {item.title} | {cell} |")
    text = INDEX_INTRO + "\n".join(rows) + "\n"
    missing = [
        problem.message
        for problem in report.problems
        if problem.warning and problem.message.startswith("Annex VII point ")
    ]
    if missing:
        text += "\n## Missing items\n\n"
        text += "\n".join(f"- {line}" for line in missing) + "\n"
    return text


def write_text(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8", newline="\n")


def parse_args(argv: list[str]) -> tuple[Path | None, Path | None, bool] | int:
    output: Path | None = None
    check: Path | None = None
    strict = False
    args = list(argv)
    while args:
        arg = args.pop(0)
        if arg in ("-h", "--help"):
            print(USAGE)
            return 0
        if arg == "--strict":
            strict = True
        elif arg == "--output" and args:
            output = Path(args.pop(0))
        elif arg == "--check" and args:
            check = Path(args.pop(0))
        else:
            print(USAGE, file=sys.stderr)
            return 2
    return output, check, strict


def main(argv: list[str] | None = None) -> int:
    try:
        args = list(sys.argv[1:] if argv is None else argv)
        parsed = parse_args(args)
        if isinstance(parsed, int):
            return parsed
        output, check, strict = parsed
        try:
            tracked = sd.tracked_files(ROOT)
        except (OSError, subprocess.CalledProcessError) as err:
            print(f"cannot list files with git ls-files: {err}", file=sys.stderr)
            return 2
        report = build_index(ROOT, tracked)
        index = format_index(report)
        for problem in report.problems:
            print(problem, file=sys.stderr)
        if output is not None:
            write_text(output if output.is_absolute() else ROOT / output, index)
        else:
            sys.stdout.write(index)
        if check is not None:
            path = check if check.is_absolute() else ROOT / check
            try:
                expected = path.read_text(encoding="utf-8")
            except OSError as err:
                print(f"{path}: cannot read the file: {err}", file=sys.stderr)
                return 1
            if expected.replace("\r\n", "\n") != index:
                print(f"{path}: the generated index differs from the file", file=sys.stderr)
                return 1
        errors = sum(not p.warning for p in report.problems)
        warnings = sum(p.warning for p in report.problems)
        print(
            f"{report.scanned} documentation files indexed: {errors} errors, {warnings} warnings",
            file=sys.stderr if output is None else sys.stdout,
        )
        return 1 if errors or (strict and warnings) else 0
    except (OSError, ValueError) as err:
        print(f"{os.path.basename(__file__)}: cannot index: {err}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.stdout.reconfigure(errors="backslashreplace")  # type: ignore[union-attr]
    sys.exit(main())
