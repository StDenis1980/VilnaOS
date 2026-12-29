#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Tests for tools/check_cra_docs.py (D316).

Every test builds a small made-up repository in a temporary folder; the last
tests run the check on the real repository. No network, no root.

Run: python3 -m pytest tools/test_check_cra_docs.py
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

sys.dont_write_bytecode = True
TOOLS = Path(__file__).resolve().parent
CHECK = TOOLS / "check_cra_docs.py"
REPO = TOOLS.parent

CLEAN_README = """# CRA documentation

See [technical](technical.md), [support](support-period.md#proposal) and
[the policy](../../SECURITY.md).

## Contents

| Document | What |
| --- | --- |
| technical | overview |
"""

CLEAN_TECH = """# Technical documentation

## 1. Product

A desktop operating system.

## 2. Architecture

### 2.1 Base

Read-only root file system, see [details](technical.md#21-base).

## 3. Updates

Daily updates from signed repositories.
"""

CLEAN_SUPPORT = """# Support period

## Proposal

At least **5 years** from the first stable release.
"""

CLEAN_SECURITY = """# Security

## Supported versions and support period

The support period will not be shorter than five years from the first stable release.
"""


def make_repo(tmp_path: Path, files: dict[str, str | bytes] | None = None) -> Path:
    root = tmp_path / "repo"
    base: dict[str, str | bytes] = {
        "docs/cra/README.md": CLEAN_README,
        "docs/cra/technical.md": CLEAN_TECH,
        "docs/cra/support-period.md": CLEAN_SUPPORT,
        "SECURITY.md": CLEAN_SECURITY,
    }
    if files:
        for key, value in files.items():
            if value is None:
                base.pop(key, None)
            else:
                base[key] = value
    for rel, data in base.items():
        path = root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        if isinstance(data, bytes):
            path.write_bytes(data)
        else:
            path.write_text(data, encoding="utf-8")
    root.mkdir(parents=True, exist_ok=True)
    return root


def run(
    root: Path | None,
    *args: str,
    enable: bool = True,
    env_flag: str | None = None,
) -> subprocess.CompletedProcess[str]:
    env = dict(os.environ)
    env.pop("VILNA_CHECK_CRA_DOCS", None)
    if env_flag is not None:
        env["VILNA_CHECK_CRA_DOCS"] = env_flag
    cmd = [sys.executable, str(CHECK)]
    if enable:
        cmd.append("--enable")
    if root is not None:
        cmd += ["--root", str(root)]
    cmd += list(args)
    return subprocess.run(cmd, capture_output=True, text=True, env=env, timeout=120, check=False)


def rules(proc: subprocess.CompletedProcess[str]) -> list[str]:
    found = []
    for line in proc.stderr.splitlines():
        parts = line.split(": error: ")
        if len(parts) == 2:
            found.append(parts[1].split(":", 1)[0])
    return found


# ------------------------------------------------------------------ clean and switch


def test_clean_fixture_passes(tmp_path: Path) -> None:
    proc = run(make_repo(tmp_path))
    assert proc.returncode == 0, proc.stderr
    assert "3 CRA drafts checked" in proc.stdout
    assert "0 errors" in proc.stdout


def test_off_by_default(tmp_path: Path) -> None:
    proc = run(make_repo(tmp_path), enable=False)
    assert proc.returncode == 2
    assert "VILNA_CHECK_CRA_DOCS=1" in proc.stderr


def test_env_flag_turns_on(tmp_path: Path) -> None:
    proc = run(make_repo(tmp_path), enable=False, env_flag="1")
    assert proc.returncode == 0, proc.stderr


@pytest.mark.parametrize("value", ["0", "", "yes", "true"])
def test_env_flag_other_values_stay_off(tmp_path: Path, value: str) -> None:
    proc = run(make_repo(tmp_path), enable=False, env_flag=value)
    assert proc.returncode == 2


def test_enable_option_turns_on(tmp_path: Path) -> None:
    assert run(make_repo(tmp_path), enable=True).returncode == 0


def test_enable_env_constant() -> None:
    sys.path.insert(0, str(TOOLS))
    try:
        import check_cra_docs
    finally:
        sys.path.remove(str(TOOLS))
    assert check_cra_docs.ENABLE_ENV == "VILNA_CHECK_CRA_DOCS"


def test_help_exits_zero() -> None:
    proc = run(None, "--help", enable=False)
    assert proc.returncode == 0
    assert "--root" in proc.stdout


def test_unknown_option_is_usage_error(tmp_path: Path) -> None:
    proc = run(make_repo(tmp_path), "--no-such-option")
    assert proc.returncode == 2
    assert "error" in proc.stderr


def test_root_not_a_folder(tmp_path: Path) -> None:
    proc = run(tmp_path / "missing")
    assert proc.returncode == 2
    assert "cannot check" in proc.stderr


def test_missing_cra_folder(tmp_path: Path) -> None:
    root = tmp_path / "empty"
    root.mkdir()
    proc = run(root)
    assert proc.returncode == 2
    assert "docs/cra: missing" in proc.stderr


def test_cra_folder_without_markdown(tmp_path: Path) -> None:
    root = make_repo(tmp_path)
    for path in (root / "docs/cra").iterdir():
        path.unlink()
    (root / "docs/cra/notes.txt").write_text("x", encoding="utf-8")
    proc = run(root)
    assert proc.returncode == 2
    assert "no Markdown drafts" in proc.stderr


def test_cra_dir_traversal_rejected(tmp_path: Path) -> None:
    proc = run(make_repo(tmp_path), "--cra-dir", "../")
    assert proc.returncode == 2


# ------------------------------------------------------------------ links


def test_broken_file_link(tmp_path: Path) -> None:
    root = make_repo(tmp_path, {"docs/cra/README.md": CLEAN_README + "\n[gone](missing.md)\n"})
    proc = run(root)
    assert proc.returncode == 1
    assert "broken-link" in rules(proc)
    assert "docs/cra/README.md:" in proc.stderr


def test_broken_anchor_same_file(tmp_path: Path) -> None:
    root = make_repo(tmp_path, {"docs/cra/README.md": CLEAN_README + "\n[x](#no-such-heading)\n"})
    proc = run(root)
    assert proc.returncode == 1
    assert rules(proc) == ["broken-anchor"]


def test_broken_anchor_other_file(tmp_path: Path) -> None:
    root = make_repo(
        tmp_path, {"docs/cra/README.md": CLEAN_README + "\n[x](technical.md#nowhere)\n"}
    )
    proc = run(root)
    assert proc.returncode == 1
    assert rules(proc) == ["broken-anchor"]


def test_good_anchors_cyrillic_and_duplicates(tmp_path: Path) -> None:
    tech = CLEAN_TECH + "\n## Дати\n\nТекст.\n\n## Дати\n\nЩе текст.\n"
    readme = CLEAN_README + "\n[a](technical.md#дати) [b](technical.md#дати-1) [c](#contents)\n"
    root = make_repo(tmp_path, {"docs/cra/technical.md": tech, "docs/cra/README.md": readme})
    proc = run(root)
    assert proc.returncode == 0, proc.stderr


def test_explicit_html_anchor(tmp_path: Path) -> None:
    tech = CLEAN_TECH + '\n<a id="custom-anchor"></a>\n'
    root = make_repo(
        tmp_path,
        {
            "docs/cra/technical.md": tech,
            "docs/cra/README.md": CLEAN_README + "\n[a](technical.md#custom-anchor)\n",
        },
    )
    assert run(root).returncode == 0


def test_path_traversal_link(tmp_path: Path) -> None:
    root = make_repo(
        tmp_path, {"docs/cra/README.md": CLEAN_README + "\n[x](../../../outside.md)\n"}
    )
    proc = run(root)
    assert proc.returncode == 1
    assert rules(proc) == ["path-traversal"]


def test_symlink_escape_link(tmp_path: Path) -> None:
    root = make_repo(tmp_path, {"docs/cra/README.md": CLEAN_README + "\n[x](../leak.md)\n"})
    outside = tmp_path / "outside.md"
    outside.write_text("# outside\n", encoding="utf-8")
    (root / "docs/leak.md").symlink_to(outside)
    proc = run(root)
    assert proc.returncode == 1
    assert rules(proc) == ["symlink-escape"]


def test_symlink_inside_repo_is_fine(tmp_path: Path) -> None:
    root = make_repo(tmp_path, {"docs/cra/README.md": CLEAN_README + "\n[x](../alias.md)\n"})
    (root / "docs/alias.md").symlink_to("cra/technical.md")
    proc = run(root)
    assert proc.returncode == 0, proc.stderr


def test_empty_link_target(tmp_path: Path) -> None:
    root = make_repo(tmp_path, {"docs/cra/README.md": CLEAN_README + "\n[]()\n"})
    proc = run(root)
    assert proc.returncode == 1
    assert rules(proc) == ["empty-link"]


def test_unclosed_link(tmp_path: Path) -> None:
    root = make_repo(tmp_path, {"docs/cra/README.md": CLEAN_README + "\n[text](technical.md\n"})
    proc = run(root)
    assert proc.returncode == 1
    assert "bad-link-syntax" in rules(proc)


def test_reference_links(tmp_path: Path) -> None:
    text = CLEAN_README + "\n[ok][tech] and [bad][missing]\n\n[tech]: technical.md\n"
    proc = run(make_repo(tmp_path, {"docs/cra/README.md": text}))
    assert proc.returncode == 1
    assert rules(proc) == ["undefined-reference"]


def test_reference_definition_broken(tmp_path: Path) -> None:
    text = CLEAN_README + "\n[see][gone]\n\n[gone]: nowhere.md\n"
    proc = run(make_repo(tmp_path, {"docs/cra/README.md": text}))
    assert proc.returncode == 1
    assert "broken-link" in rules(proc)


def test_links_in_code_are_ignored(tmp_path: Path) -> None:
    text = CLEAN_README + "\n```\n[x](missing.md)\n```\n\nInline `[y](missing.md)` here.\n"
    proc = run(make_repo(tmp_path, {"docs/cra/README.md": text}))
    assert proc.returncode == 0, proc.stderr


def test_external_links_are_not_fetched(tmp_path: Path) -> None:
    text = CLEAN_README + (
        "\n[a](https://example.invalid/page) [b](http://example.invalid) "
        "[c](mailto:security@example.invalid)\n"
    )
    proc = run(make_repo(tmp_path, {"docs/cra/README.md": text}))
    assert proc.returncode == 0, proc.stderr


@pytest.mark.parametrize("target", ["https://", "https:///path", "mailto:nobody"])
def test_external_link_bad_syntax(tmp_path: Path, target: str) -> None:
    text = CLEAN_README + f"\n[a]({target})\n"
    proc = run(make_repo(tmp_path, {"docs/cra/README.md": text}))
    assert proc.returncode == 1
    assert rules(proc) == ["invalid-external-link"]


def test_folder_link_is_fine(tmp_path: Path) -> None:
    root = make_repo(tmp_path, {"docs/cra/README.md": CLEAN_README + "\n[adr](../adr/)\n"})
    (root / "docs/adr").mkdir()
    assert run(root).returncode == 0


# ------------------------------------------------------------------ sections


def test_empty_leaf_section(tmp_path: Path) -> None:
    tech = CLEAN_TECH + "\n## 4. Empty\n\n## 5. Next\n\nText.\n"
    proc = run(make_repo(tmp_path, {"docs/cra/technical.md": tech}))
    assert proc.returncode == 1
    assert rules(proc) == ["empty-section"]
    assert "docs/cra/technical.md:" in proc.stderr


def test_empty_section_at_end(tmp_path: Path) -> None:
    tech = CLEAN_TECH + "\n## Last\n\n"
    proc = run(make_repo(tmp_path, {"docs/cra/technical.md": tech}))
    assert proc.returncode == 1
    assert rules(proc) == ["empty-section"]


@pytest.mark.parametrize(
    "body",
    ["TODO", "TBD.", "FIXME", "XXX", "...", "…", "coming soon", "- TODO", "**TBD**", "буде додано"],
)
def test_placeholder_only_section(tmp_path: Path, body: str) -> None:
    tech = CLEAN_TECH + f"\n## Later\n\n{body}\n"
    proc = run(make_repo(tmp_path, {"docs/cra/technical.md": tech}))
    assert proc.returncode == 1
    assert rules(proc) == ["placeholder-section"]


def test_empty_table_and_list_section(tmp_path: Path) -> None:
    tech = CLEAN_TECH + "\n## Table\n\n| A | B |\n| --- | --- |\n\n## List\n\n-\n-\n"
    proc = run(make_repo(tmp_path, {"docs/cra/technical.md": tech}))
    assert proc.returncode == 1
    assert rules(proc) == ["empty-section", "empty-section"]


def test_parent_heading_with_non_empty_child(tmp_path: Path) -> None:
    tech = CLEAN_TECH + "\n## Parent\n\n### Child\n\nReal content here.\n"
    proc = run(make_repo(tmp_path, {"docs/cra/technical.md": tech}))
    assert proc.returncode == 0, proc.stderr


def test_parent_heading_with_empty_child(tmp_path: Path) -> None:
    tech = CLEAN_TECH + "\n## Parent\n\n### Child\n"
    proc = run(make_repo(tmp_path, {"docs/cra/technical.md": tech}))
    assert proc.returncode == 1
    assert rules(proc) == ["empty-section", "empty-section"]


def test_section_with_code_block_is_not_empty(tmp_path: Path) -> None:
    tech = CLEAN_TECH + "\n## Diagram\n\n```\na -> b\n```\n"
    proc = run(make_repo(tmp_path, {"docs/cra/technical.md": tech}))
    assert proc.returncode == 0, proc.stderr


def test_heading_inside_code_is_not_a_section(tmp_path: Path) -> None:
    tech = CLEAN_TECH + "\n```\n## not a heading\n```\n"
    proc = run(make_repo(tmp_path, {"docs/cra/technical.md": tech}))
    assert proc.returncode == 0, proc.stderr


# ------------------------------------------------------------------ support periods


def test_conflicting_years(tmp_path: Path) -> None:
    tech = CLEAN_TECH + "\n## Support\n\nThe support period is 3 years.\n"
    proc = run(make_repo(tmp_path, {"docs/cra/technical.md": tech}))
    assert proc.returncode == 1
    assert "support-conflict" in rules(proc)


def test_years_versus_months(tmp_path: Path) -> None:
    support = "# Support period\n\n## Proposal\n\nThe support period is 36 months.\n"
    proc = run(make_repo(tmp_path, {"docs/cra/support-period.md": support}))
    assert proc.returncode == 1
    assert "support-conflict" in rules(proc)


def test_months_equal_to_years_agree(tmp_path: Path) -> None:
    support = "# Support period\n\n## Proposal\n\nThe support period is 60 months.\n"
    proc = run(make_repo(tmp_path, {"docs/cra/support-period.md": support}))
    assert proc.returncode == 0, proc.stderr


def test_conflict_with_canonical_security_md(tmp_path: Path) -> None:
    security = CLEAN_SECURITY.replace("five years", "seven years")
    support = "# Support period\n\n## Proposal\n\nThe support period is 5 years.\n"
    proc = run(
        make_repo(tmp_path, {"SECURITY.md": security, "docs/cra/support-period.md": support})
    )
    assert proc.returncode == 1
    assert "support-conflict" in rules(proc)
    assert "SECURITY.md" in proc.stderr


def test_longer_than_minimum_is_fine(tmp_path: Path) -> None:
    support = "# Support period\n\n## Proposal\n\nThe support period is 7 years.\n"
    proc = run(make_repo(tmp_path, {"docs/cra/support-period.md": support}))
    assert proc.returncode == 0, proc.stderr


UK_SUPPORT = (
    "# Строк підтримки\n\n## Proposal\n\nНе менше **5 років** від першого стабільного випуску.\n"
)


def test_multilingual_conflict_uk(tmp_path: Path) -> None:
    other = CLEAN_TECH + "\nСтрок підтримки — 3 роки.\n"
    root = make_repo(
        tmp_path, {"docs/cra/support-period.md": UK_SUPPORT, "docs/cra/technical.md": other}
    )
    proc = run(root)
    assert proc.returncode == 1
    assert "support-conflict" in rules(proc)


def test_multilingual_conflict_es(tmp_path: Path) -> None:
    other = CLEAN_TECH + "\nEl periodo de soporte es de 3 años.\n"
    root = make_repo(
        tmp_path, {"docs/cra/support-period.md": UK_SUPPORT, "docs/cra/technical.md": other}
    )
    proc = run(root)
    assert proc.returncode == 1
    assert "support-conflict" in rules(proc)


def test_multilingual_agreement_es_en(tmp_path: Path) -> None:
    other = CLEAN_TECH + "\nEl periodo de soporte es de cinco años. Support period: 5 years.\n"
    root = make_repo(
        tmp_path, {"docs/cra/support-period.md": UK_SUPPORT, "docs/cra/technical.md": other}
    )
    proc = run(root)
    assert proc.returncode == 0, proc.stderr


def test_other_products_are_not_compared(tmp_path: Path) -> None:
    support = CLEAN_SUPPORT + (
        "\n## Factors\n\n| Factor | Data |\n| --- | --- |\n"
        "| Similar products | Ubuntu LTS 5 years, a Fedora release about 13 months |\n"
    )
    proc = run(make_repo(tmp_path, {"docs/cra/support-period.md": support}))
    assert proc.returncode == 0, proc.stderr


def test_conflicting_end_dates(tmp_path: Path) -> None:
    support = CLEAN_SUPPORT + "\nSupport ends in 2031.\n"
    tech = CLEAN_TECH + "\nThe end of support is until 2032.\n"
    root = make_repo(
        tmp_path, {"docs/cra/support-period.md": support, "docs/cra/technical.md": tech}
    )
    proc = run(root)
    assert proc.returncode == 1
    assert "support-conflict" in rules(proc)


def test_same_end_dates_agree(tmp_path: Path) -> None:
    support = CLEAN_SUPPORT + "\nSupport ends in 2031.\n"
    tech = CLEAN_TECH + "\nКінець підтримки — до 2031 року.\n"
    root = make_repo(
        tmp_path, {"docs/cra/support-period.md": support, "docs/cra/technical.md": tech}
    )
    proc = run(root)
    assert proc.returncode == 0, proc.stderr


# ------------------------------------------------------------------ JSON


def test_json_clean(tmp_path: Path) -> None:
    proc = run(make_repo(tmp_path), "--json")
    assert proc.returncode == 0
    data = json.loads(proc.stdout)
    assert data["ok"] is True
    assert data["exit_code"] == 0
    assert data["findings"] == []


def test_json_findings(tmp_path: Path) -> None:
    root = make_repo(tmp_path, {"docs/cra/README.md": CLEAN_README + "\n[gone](missing.md)\n"})
    proc = run(root, "--json")
    assert proc.returncode == 1
    data = json.loads(proc.stdout)
    assert data["ok"] is False
    assert data["findings"][0]["rule"] == "broken-link"
    assert data["findings"][0]["path"] == "docs/cra/README.md"


def test_json_when_off(tmp_path: Path) -> None:
    proc = run(make_repo(tmp_path), "--json", enable=False)
    assert proc.returncode == 2
    data = json.loads(proc.stdout)
    assert data["exit_code"] == 2
    assert "VILNA_CHECK_CRA_DOCS" in data["error"]


def test_json_input_error(tmp_path: Path) -> None:
    root = tmp_path / "empty"
    root.mkdir()
    proc = run(root, "--json")
    assert proc.returncode == 2
    assert json.loads(proc.stdout)["exit_code"] == 2


# ------------------------------------------------------------------ hostile input


def test_symlink_draft_is_refused(tmp_path: Path) -> None:
    root = make_repo(tmp_path)
    target = root / "docs/cra/technical.md"
    target.unlink()
    target.symlink_to(root / "SECURITY.md")
    proc = run(root)
    assert proc.returncode == 2
    assert "symbolic link" in proc.stderr


def test_symlink_cra_folder_is_refused(tmp_path: Path) -> None:
    root = make_repo(tmp_path)
    real = root / "docs/cra"
    moved = root / "docs/cra-real"
    real.rename(moved)
    real.symlink_to(moved)
    proc = run(root)
    assert proc.returncode == 2
    assert "symbolic link" in proc.stderr


def test_fifo_draft_is_refused(tmp_path: Path) -> None:
    root = make_repo(tmp_path)
    fifo = root / "docs/cra/pipe.md"
    os.mkfifo(fifo)
    proc = run(root)
    assert proc.returncode == 2
    assert "not a regular file" in proc.stderr


def test_oversized_draft_is_refused(tmp_path: Path) -> None:
    root = make_repo(tmp_path, {"docs/cra/big.md": b"# Big\n\n" + b"x" * (3 * 1024 * 1024)})
    proc = run(root)
    assert proc.returncode == 2
    assert "larger than" in proc.stderr


def test_invalid_utf8_is_refused(tmp_path: Path) -> None:
    root = make_repo(tmp_path, {"docs/cra/bad.md": b"# Bad\n\n\xff\xfe text\n"})
    proc = run(root)
    assert proc.returncode == 2
    assert "not valid UTF-8" in proc.stderr


def test_nul_bytes_are_refused(tmp_path: Path) -> None:
    root = make_repo(tmp_path, {"docs/cra/nul.md": b"# Nul\n\ntext\x00more\n"})
    proc = run(root)
    assert proc.returncode == 2
    assert "NUL byte" in proc.stderr


def test_folder_named_like_draft_is_refused(tmp_path: Path) -> None:
    root = make_repo(tmp_path)
    (root / "docs/cra/dir.md").mkdir()
    proc = run(root)
    assert proc.returncode == 2


def test_deep_nesting_is_refused(tmp_path: Path) -> None:
    root = make_repo(tmp_path)
    deep = root / "docs/cra"
    for _ in range(20):
        deep = deep / "d"
    deep.mkdir(parents=True)
    (deep / "x.md").write_text("# x\n\ny\n", encoding="utf-8")
    proc = run(root)
    assert proc.returncode == 2
    assert "deeper" in proc.stderr


def test_control_characters_do_not_break_output(tmp_path: Path) -> None:
    text = CLEAN_README + "\n[x](missing\x1b[31m.md) [y](#a\u202eb)\n"
    proc = run(make_repo(tmp_path, {"docs/cra/README.md": text}))
    assert proc.returncode == 1
    assert "\x1b" not in proc.stderr
    assert "\u202e" not in proc.stderr


def test_hostile_brackets_finish_quickly(tmp_path: Path) -> None:
    text = CLEAN_README + "\n" + "[" * 200_000 + "\n" + "[a](" * 100_000 + "\n"
    proc = run(make_repo(tmp_path, {"docs/cra/big.md": text}))
    assert proc.returncode in (0, 1)


def test_check_does_not_write(tmp_path: Path) -> None:
    root = make_repo(tmp_path)
    before = sorted((str(p.relative_to(root)), p.stat().st_size) for p in root.rglob("*"))
    run(root)
    after = sorted((str(p.relative_to(root)), p.stat().st_size) for p in root.rglob("*"))
    assert before == after


# ------------------------------------------------------------------ the real repository


def test_live_repository_runs() -> None:
    proc = run(REPO)
    assert proc.returncode in (0, 1), proc.stderr
    assert "CRA drafts checked" in proc.stdout
    assert "Traceback" not in proc.stderr


def test_live_repository_has_the_cra_drafts() -> None:
    names = sorted(p.name for p in (REPO / "docs/cra").glob("*.md"))
    assert "technical-documentation.md" in names
    assert "support-period.md" in names
