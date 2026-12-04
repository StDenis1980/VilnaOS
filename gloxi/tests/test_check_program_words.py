# SPDX-License-Identifier: GPL-3.0-or-later
"""Checks for the word stems that choose Vilna's program functions."""

from __future__ import annotations

import importlib.util
import sys
import textwrap
from pathlib import Path

import pytest
from helpers import needs_checkout

ROOT = Path(__file__).resolve().parents[2]
CHECKER = Path(__file__).resolve().parents[1] / "tools" / "check_program_words.py"


def load_checker():
    spec = importlib.util.spec_from_file_location("check_program_words", CHECKER)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


check = load_checker()

LANGS = check.LANGUAGE_LINES

# One stem per language line, long enough, and distinct from other programs.
STEMS_14 = (
    "кирилслово",
    "englishword",
    "palabras",
    "polskiewyraz",
    "deutschwort",
    "motfrancais",
    "parolaitaliana",
    "cuvintroman",
    "ceskeslovo",
    "lietuviuod",
    "catalaparaula",
    "galegopabra",
    "euskalhitza",
    "palavraverde",
)


def line14(*extra: str, tag: str = "") -> str:
    """A 14-line stem list; optional extra stems go on the first (uk) line.

    ``tag`` prefixes every language stem so two operations do not share them.
    """
    stems = [f"{tag}{s}" for s in STEMS_14]
    first = ", ".join(f'"{s}"' for s in (*extra, stems[0])) if extra else f'"{stems[0]}"'
    rest = ",\n  ".join(first if i == 0 else f'"{stems[i]}"' for i in range(14))
    return "[\n  " + rest + ",\n]"


def words_toml(entries: str) -> str:
    return (
        "# SPDX-License-Identifier: GPL-3.0-or-later\n"
        "# Order of the lines: uk, en, es, pl, de, fr, it, ro, cs, lt, "
        "ca (with\n# Valencian), gl, eu, pt.\n\n" + textwrap.dedent(entries).strip() + "\n"
    )


def write_checkout(
    tmp_path: Path,
    *,
    words: str,
    manifests: dict[str, list[str]] | None = None,
    mcp: dict[str, list[str]] | None = None,
) -> Path:
    """A tiny checkout with manifests, a stems file, and optional MCP TOOLS."""
    root = tmp_path / "vilna"
    (root / "sandro/src/sandro/manifests").mkdir(parents=True)
    (root / "gloxi/src/gloxi/data").mkdir(parents=True)
    (root / "mcp").mkdir()
    (root / "gloxi/src/gloxi/data/program_words.toml").write_text(words, encoding="utf-8")
    if manifests is None:
        manifests = {"org.vilna.mcp.mail": ["read_message"]}
    for tool, operations in manifests.items():
        body = [f'tool = "{tool}"', 'description = "Test program"', ""]
        for name in operations:
            body += [f"[operations.{name}]", f'summary = "{name}"', ""]
        (root / "sandro/src/sandro/manifests" / f"{tool}.toml").write_text(
            "\n".join(body), encoding="utf-8"
        )
    if mcp:
        for rel, names in mcp.items():
            path = root / rel
            path.parent.mkdir(parents=True, exist_ok=True)
            items = ",\n    ".join(f'_tool("{n}", "x", {{}}, [])' for n in names)
            path.write_text(
                "def _tool(name, description, props, required):\n"
                '    return {"name": name}\n\n'
                f"TOOLS = [\n    {items},\n]\n",
                encoding="utf-8",
            )
    return root


def run(root: Path, words: Path | None = None, argv: list[str] | None = None):
    words = words or root / "gloxi/src/gloxi/data/program_words.toml"
    return check.check_words(root=root, words=words)


def problems_by_rule(report) -> dict[str, list]:
    out: dict[str, list] = {}
    for problem in report.problems:
        out.setdefault(problem.rule, []).append(problem)
    return out


@needs_checkout
def test_the_real_checkout_has_no_errors():
    report = check.check_words(root=ROOT, words=ROOT / check.WORDS_REL)
    errors = [p for p in report.problems if not p.warning]
    assert errors == []
    assert report.offered
    missing = [p for p in report.problems if p.rule in {"missing-program", "missing-operation"}]
    assert missing and all(p.warning and "(LEGACY)" in p.message for p in missing)
    assert any(p.rule == "not-offered" and "files" in p.message for p in report.problems)
    # Backups: the model sees only status and run_now, and those have stems.
    assert not any(p.rule == "not-offered" and "backup" in p.message for p in report.problems)
    assert not any("org.vilna.mcp.backup" in p.message for p in missing)
    assert any(p.rule == "unlisted" and "installer" in p.path for p in report.problems)


@needs_checkout
def test_cli_on_the_real_checkout_returns_zero():
    assert check.main(["--root", str(ROOT)]) == 0


def test_cli_help_returns_zero():
    with pytest.raises(SystemExit) as caught:
        # argparse may print help and raise, or main() catches it
        check.build_parser().parse_args(["-h"])
    assert caught.value.code in (0, None)
    assert check.main(["-h"]) == 0


def test_cli_unknown_flag_returns_two():
    assert check.main(["--no-such-flag"]) == 2


def test_cli_missing_checkout_returns_two(tmp_path, capsys):
    assert check.main(["--root", str(tmp_path / "gone")]) == 2
    assert "not a directory" in capsys.readouterr().err


def test_cli_missing_words_file_returns_two(tmp_path, capsys):
    root = write_checkout(tmp_path, words=words_toml(""))
    assert check.main(["--root", str(root), "--words", str(tmp_path / "no.toml")]) == 2
    assert "not found" in capsys.readouterr().err


@needs_checkout
def test_strict_turns_legacy_warnings_into_a_failure():
    assert check.main(["--root", str(ROOT), "--strict"]) == 1


def test_a_complete_stems_file_has_no_missing_gaps(tmp_path):
    root = write_checkout(
        tmp_path,
        words=words_toml(
            f"""
            ["org.vilna.mcp.mail"]
            words = {line14()}

            ["org.vilna.mcp.mail".operations]
            read_message = {line14()}
            """
        ),
        manifests={"org.vilna.mcp.mail": ["read_message"]},
    )
    report = run(root)
    gaps = [p for p in report.problems if p.rule.startswith("missing")]
    assert gaps == []
    assert not any(not p.warning for p in report.problems)


def test_a_new_program_without_stems_is_an_error(tmp_path):
    root = write_checkout(
        tmp_path,
        words=words_toml(""),
        manifests={"org.vilna.mcp.notes": ["read"]},
    )
    report = run(root)
    errors = [p for p in report.problems if not p.warning]
    assert any(p.rule == "missing-program" and "notes" in p.message for p in errors)
    assert any(p.rule == "missing-operation" and "read" in p.message for p in errors)
    assert all("(LEGACY)" not in p.message for p in errors)


def test_a_legacy_gap_stays_a_warning_and_a_new_one_is_an_error(tmp_path):
    root = write_checkout(
        tmp_path,
        words=words_toml(""),
        manifests={
            "org.vilna.mcp.apps": ["install"],
            "org.vilna.mcp.notes": ["read"],
        },
    )
    report = run(root)
    by = problems_by_rule(report)
    apps = [p for p in by["missing-program"] if "apps" in p.message]
    notes = [p for p in by["missing-program"] if "notes" in p.message]
    assert apps and apps[0].warning and "(LEGACY)" in apps[0].message
    assert notes and not notes[0].warning and "(LEGACY)" not in notes[0].message


def test_a_short_stem_without_a_dollar_is_an_error(tmp_path):
    root = write_checkout(
        tmp_path,
        words=words_toml(
            f"""
            ["org.vilna.mcp.mail"]
            words = {line14("ab")}

            ["org.vilna.mcp.mail".operations]
            read_message = {line14()}
            """
        ),
    )
    report = run(root)
    errors = [p for p in report.problems if p.rule == "short-stem"]
    assert errors and not errors[0].warning
    assert "ab" in errors[0].message


def test_a_short_exact_match_is_allowed(tmp_path):
    root = write_checkout(
        tmp_path,
        words=words_toml(
            f"""
            ["org.vilna.mcp.mail"]
            words = {line14("ab$")}

            ["org.vilna.mcp.mail".operations]
            read_message = {line14()}
            """
        ),
    )
    report = run(root)
    assert [p for p in report.problems if p.rule == "short-stem"] == []


def test_a_stem_with_spaces_or_a_dollar_in_the_middle_is_an_error(tmp_path):
    root = write_checkout(
        tmp_path,
        words=words_toml(
            f"""
            ["org.vilna.mcp.mail"]
            words = {line14("two words", "pre$fix")}

            ["org.vilna.mcp.mail".operations]
            read_message = {line14()}
            """
        ),
    )
    report = run(root)
    bad = [p for p in report.problems if p.rule == "bad-stem"]
    assert len(bad) >= 2
    assert any("spaces" in p.message for p in bad)
    assert any("$" in p.message for p in bad)


def test_a_stem_in_most_operations_is_too_common(tmp_path):
    # Three operations: a stem on two of them is more than half, so _scores
    # would drop it.
    common = "spilneslovo"
    stems_a = line14(common, tag="aaa")
    stems_b = line14(common, tag="bbb")
    stems_c = line14(tag="ccc")
    root = write_checkout(
        tmp_path,
        words=words_toml(
            f"""
            ["org.vilna.mcp.mail"]
            words = {line14()}

            ["org.vilna.mcp.mail".operations]
            one = {stems_a}
            two = {stems_b}
            three = {stems_c}
            """
        ),
        manifests={"org.vilna.mcp.mail": ["one", "two", "three"]},
    )
    report = run(root)
    common_problems = [p for p in report.problems if p.rule == "common-stem"]
    assert common_problems
    assert any(common in p.message for p in common_problems)
    assert all("three" not in p.message for p in common_problems)


def test_a_rare_stem_is_not_flagged_as_common(tmp_path):
    root = write_checkout(
        tmp_path,
        words=words_toml(
            f"""
            ["org.vilna.mcp.mail"]
            words = {line14()}

            ["org.vilna.mcp.mail".operations]
            one = {line14("ridkislovo", tag="aaa")}
            two = {line14(tag="bbb")}
            three = {line14(tag="ccc")}
            """
        ),
        manifests={"org.vilna.mcp.mail": ["one", "two", "three"]},
    )
    report = run(root)
    assert [p for p in report.problems if p.rule == "common-stem"] == []


def test_missing_language_lines_are_reported(tmp_path):
    short = "[\n  " + ",\n  ".join(f'"{s}"' for s in STEMS_14[:10]) + ",\n]"
    root = write_checkout(
        tmp_path,
        words=words_toml(
            f"""
            ["org.vilna.mcp.mail"]
            words = {short}

            ["org.vilna.mcp.mail".operations]
            read_message = {line14()}
            """
        ),
    )
    report = run(root)
    missing = [p for p in report.problems if p.rule == "missing-language"]
    assert missing
    assert "ca (with Valencian)" in missing[0].message
    assert "pt" in missing[0].message
    assert not missing[0].warning  # not a known main gap


def test_an_empty_language_line_is_a_gap(tmp_path):
    # Fewer than 14 stem-lines: the trailing languages are missing.
    thirteen = "[\n  " + ",\n  ".join(f'"{s}"' for s in STEMS_14[:13]) + ",\n]"
    root = write_checkout(
        tmp_path,
        words=words_toml(
            f"""
            ["org.vilna.mcp.mail"]
            words = {thirteen}

            ["org.vilna.mcp.mail".operations]
            read_message = {line14()}
            """
        ),
    )
    report = run(root)
    missing = [p for p in report.problems if p.rule == "missing-language"]
    assert missing and "pt" in missing[0].message


def test_extra_lines_before_the_language_grid_are_allowed(tmp_path):
    # 17 lines: 3 extra + 14 language lines, as in mail.search_messages.
    extras = ['"napysal"', '"geschrieben"', '"parase"']
    grid = [f'"{s}"' for s in STEMS_14]
    body = "[\n  " + ",\n  ".join(extras + grid) + ",\n]"
    root = write_checkout(
        tmp_path,
        words=words_toml(
            f"""
            ["org.vilna.mcp.mail"]
            words = {body}

            ["org.vilna.mcp.mail".operations]
            read_message = {line14()}
            """
        ),
    )
    report = run(root)
    assert [p for p in report.problems if p.rule == "missing-language"] == []
    groups = check.parse_words_file(root / "gloxi/src/gloxi/data/program_words.toml")[
        "org.vilna.mcp.mail"
    ][""]
    # The language grid is the last 14 lines, not the extra "wrote" stems.
    assert groups.lines[0] == (STEMS_14[0],)
    assert "napysal" in groups.stems and "napysal" not in groups.lines[0]


def test_a_wrapped_ukrainian_first_line_still_covers_all_languages(tmp_path):
    # 15 lines, as in mail.read_message: a wrapped Ukrainian line, then the
    # rest of the language grid. The last 14 still cover uk..pt.
    lines = ['"прочитати"', '"прислав"'] + [f'"{s}"' for s in STEMS_14[1:]]
    assert len(lines) == 15
    body = "[\n  " + ",\n  ".join(lines) + ",\n]"
    root = write_checkout(
        tmp_path,
        words=words_toml(
            f"""
            ["org.vilna.mcp.mail"]
            words = {body}

            ["org.vilna.mcp.mail".operations]
            read_message = {line14()}
            """
        ),
    )
    report = run(root)
    assert [p for p in report.problems if p.rule == "missing-language"] == []


def test_catalan_and_valencian_share_one_language_line():
    assert "ca@valencia" not in LANGS
    assert LANGS[10] == "ca"
    assert check.LANGUAGE_LABEL["ca"] == "ca (with Valencian)"
    assert len(LANGS) == 14


def test_two_programs_may_not_share_a_program_wide_stem(tmp_path):
    root = write_checkout(
        tmp_path,
        words=words_toml(
            f"""
            ["org.vilna.mcp.mail"]
            words = {line14("spilnyj")}

            ["org.vilna.mcp.mail".operations]
            read_message = {line14()}

            ["org.vilna.mcp.notes"]
            words = {line14("spilnyj")}

            ["org.vilna.mcp.notes".operations]
            read = {line14()}
            """
        ),
        manifests={
            "org.vilna.mcp.mail": ["read_message"],
            "org.vilna.mcp.notes": ["read"],
        },
    )
    report = run(root)
    shared = [p for p in report.problems if p.rule == "shared-program-stem"]
    assert shared and "spilnyj" in shared[0].message


def test_stems_for_an_unknown_program_or_operation_are_errors(tmp_path):
    root = write_checkout(
        tmp_path,
        words=words_toml(
            f"""
            ["org.vilna.mcp.mail"]
            words = {line14()}

            ["org.vilna.mcp.mail".operations]
            read_message = {line14()}
            invent = {line14()}

            ["org.evil.notes"]
            words = {line14()}
            """
        ),
        manifests={"org.vilna.mcp.mail": ["read_message"]},
    )
    report = run(root)
    assert any(p.rule == "unknown-operation" and "invent" in p.message for p in report.problems)
    assert any(
        p.rule == "unknown-program" and "org.evil.notes" in p.message for p in report.problems
    )
    assert all(not p.warning for p in report.problems if p.rule.startswith("unknown"))


def test_built_in_tools_do_not_need_stems(tmp_path):
    root = write_checkout(
        tmp_path,
        words=words_toml(
            f"""
            ["org.vilna.mcp.mail"]
            words = {line14()}

            ["org.vilna.mcp.mail".operations]
            read_message = {line14()}
            """
        ),
        manifests={
            "org.vilna.mcp.mail": ["read_message"],
            "org.vilna.mcp.files": ["list", "read"],
            "org.vilna.gloxi.network": ["fetch"],
        },
    )
    report = run(root)
    assert "org.vilna.mcp.files" in report.built_in
    assert "org.vilna.gloxi.network" in report.built_in
    missing = [p for p in report.problems if p.rule.startswith("missing") and "files" in p.message]
    assert missing == []
    assert any(p.rule == "not-offered" for p in report.problems)


def test_stems_for_a_built_in_tool_are_an_error(tmp_path):
    root = write_checkout(
        tmp_path,
        words=words_toml(
            f"""
            ["org.vilna.mcp.mail"]
            words = {line14()}

            ["org.vilna.mcp.mail".operations]
            read_message = {line14()}

            ["org.vilna.mcp.files"]
            words = {line14()}
            """
        ),
        manifests={
            "org.vilna.mcp.mail": ["read_message"],
            "org.vilna.mcp.files": ["list"],
        },
    )
    report = run(root)
    unused = [p for p in report.problems if p.rule == "not-offered-stems"]
    assert unused and not unused[0].warning


def test_an_installer_without_a_manifest_is_only_a_warning(tmp_path):
    root = write_checkout(
        tmp_path,
        words=words_toml(
            f"""
            ["org.vilna.mcp.mail"]
            words = {line14()}

            ["org.vilna.mcp.mail".operations]
            read_message = {line14()}
            """
        ),
        manifests={"org.vilna.mcp.mail": ["read_message"]},
        mcp={"mcp/installer/src/vilna_mcp_installer/server.py": ["plan_get", "plan_validate"]},
    )
    report = run(root)
    unlisted = [p for p in report.problems if p.rule == "unlisted"]
    assert unlisted and unlisted[0].warning
    assert "plan_get" in unlisted[0].message
    assert "installer" in unlisted[0].path
    assert not any(not p.warning for p in report.problems)


def test_a_bad_toml_file_is_an_error(tmp_path):
    root = write_checkout(tmp_path, words="this is not toml = [\n")
    report = run(root)
    assert any(p.rule == "bad-file" and not p.warning for p in report.problems)


def test_accents_are_folded_like_the_messages():
    assert check.fold("Răspun") == "raspun"
    assert check.fold("Zuruck") == "zuruck"
    assert len(check.fold("le")) == 2


def test_cli_on_a_clean_checkout_prints_a_summary(tmp_path, capsys):
    root = write_checkout(
        tmp_path,
        words=words_toml(
            f"""
            ["org.vilna.mcp.mail"]
            words = {line14()}

            ["org.vilna.mcp.mail".operations]
            read_message = {line14()}
            """
        ),
        manifests={"org.vilna.mcp.mail": ["read_message"]},
    )
    assert check.main(["--root", str(root)]) == 0
    out = capsys.readouterr()
    assert "1 programs offered" in out.out
    assert "0 errors" in out.out


def test_cli_on_a_new_gap_returns_one(tmp_path):
    root = write_checkout(
        tmp_path,
        words=words_toml(""),
        manifests={"org.vilna.mcp.notes": ["read"]},
    )
    assert check.main(["--root", str(root)]) == 1


@needs_checkout
def test_main_returns_zero_one_or_two():
    assert check.main(["--root", str(ROOT)]) in {0, 1}
    assert check.main(["--no-such-flag"]) == 2
