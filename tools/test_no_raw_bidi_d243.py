#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Tests for tools/escape_invisible_d243.py and for raw BiDi characters in tests.

Two groups of tests:

* unit tests of the rewriter on temporary files: every raw BiDi or invisible
  character inside a string literal becomes the escape of its language, the
  parsed values stay equal, and contexts where an escape would change the
  value (raw strings, TOML literal strings, comments) are left alone;
* repository tests: the rewriter, run in memory over the test files of this
  checkout, keeps every Python AST and every TOML document equal; and the test
  files contain no raw BiDi or invisible characters. The last two assertions
  are `xfail(strict=True)` on unpatched `origin/main` and pass once the
  proposed diff of D243 is applied.

Every BiDi or invisible character used here is built with `chr()`, so this
file itself contains none of them. Offline, no root, Python 3.11+.
"""

from __future__ import annotations

import ast
import io
import json
import subprocess
import sys
import tomllib
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path

import pytest

TOOLS_DIR = Path(__file__).resolve().parent
REPO_ROOT = TOOLS_DIR.parent
if str(TOOLS_DIR) not in sys.path:
    sys.path.insert(0, str(TOOLS_DIR))

import escape_invisible_d243 as esc  # noqa: E402

RLO = chr(0x202E)
PDF = chr(0x202C)
LRE = chr(0x202A)
LRI = chr(0x2066)
LRM = chr(0x200E)
ZWSP = chr(0x200B)
ZWJ = chr(0x200D)
SHY = chr(0x00AD)
LS = chr(0x2028)
PS = chr(0x2029)
BOM = chr(0xFEFF)

XFAIL_BIDI = "origin/main has raw BiDi controls in test files; passes after the proposed D243 diff"
XFAIL_INVISIBLE = (
    "origin/main has raw invisible characters in test files; passes after the D243 diff"
)


def run_cli(*args: str, env: dict[str, str] | None = None) -> tuple[int, str, str]:
    out, err = io.StringIO(), io.StringIO()
    with redirect_stdout(out), redirect_stderr(err):
        code = esc.main(list(args), env={} if env is None else env)
    return code, out.getvalue(), err.getvalue()


def py_values(src: str) -> list[str]:
    vals = []
    for node in ast.walk(ast.parse(src)):
        if isinstance(node, ast.Constant):
            vals.append(repr(node.value))
    return sorted(vals)


def git(cwd: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["git", "-C", str(cwd), *args], capture_output=True, text=True, check=False
    )


# --------------------------------------------------------------------------
# Python
# --------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("src", "expected"),
    [
        (f'x = "a{RLO}b"\n', 'x = "a\\u202eb"\n'),
        (f"x = 'a{LRI}b'\n", "x = 'a\\u2066b'\n"),
        (f'x = """a{PDF}b"""\n', 'x = """a\\u202cb"""\n'),
        (f'x = f"a{RLO}"\n', 'x = f"a\\u202e"\n'),
        (f'x = "family {ZWJ} emoji"\n', 'x = "family \\u200d emoji"\n'),
        (f'x = "a{LS}b{PS}c"\n', 'x = "a\\u2028b\\u2029c"\n'),
        (f'x = "{SHY}{ZWSP}{BOM}"\n', 'x = "\\u00ad\\u200b\\ufeff"\n'),
        (f'x = "\\\\{RLO}"\n', 'x = "\\\\\\u202e"\n'),
    ],
)
def test_python_literals_are_escaped_and_keep_their_value(
    src: str, expected: str
) -> None:
    result = esc.rewrite_python("t.py", src)
    assert result.rewritten == expected
    assert result.verified, result.verify_error
    assert py_values(src) == py_values(result.rewritten)
    assert esc.count_raw(result.rewritten) == 0


def test_python_fstring_parts_around_expressions_are_escaped() -> None:
    for src in (f'x = f"a{1}{RLO}"\n', f'x = f"{RLO}{1}b"\n', f'x = f"""a{ZWJ}"""\n'):
        result = esc.rewrite_python("t.py", src)
        assert result.verified, result.verify_error
        assert esc.count_raw(result.rewritten) == 0
        assert py_values(src) == py_values(result.rewritten)
        assert "\\u20" in result.rewritten


def test_python_escaped_runtime_value_is_the_raw_character() -> None:
    raw = f'x = "{RLO}"\n'
    new = esc.rewrite_python("t.py", raw).rewritten
    ns_raw: dict[str, object] = {}
    ns_new: dict[str, object] = {}
    exec(compile(raw, "raw", "exec"), ns_raw)  # noqa: S102 - fixed test input
    exec(compile(new, "new", "exec"), ns_new)  # noqa: S102 - fixed test input
    assert ns_raw["x"] == ns_new["x"] == RLO


@pytest.mark.parametrize(
    "src",
    [
        f'x = r"a{RLO}b"\n',
        f"x = R'a{ZWSP}b'\n",
        f'x = rf"a{RLO}"\n',
        f"# comment {RLO}\nx = 1\n",
    ],
)
def test_python_unsafe_contexts_are_left_alone_and_reported(src: str) -> None:
    result = esc.rewrite_python("t.py", src)
    assert result.rewritten == src
    assert len(result.skipped) == 1
    assert not result.replacements


def test_python_char_right_after_backslash_is_left_alone() -> None:
    src = f'x = "\\{RLO}"\n'
    result = esc.rewrite_python("t.py", src)
    assert result.rewritten == src
    assert len(result.skipped) == 1


def test_leading_bom_is_not_a_finding() -> None:
    assert esc.count_raw(f'{BOM}x = "a"\n') == 0
    assert esc.count_raw(f'x = "a{BOM}"\n') == 1


def test_visible_unicode_is_not_touched() -> None:
    src = 'x = "Pryvit, caf\u00e9, \u2764"\n'
    result = esc.rewrite_python("t.py", src)
    assert result.rewritten == src
    assert not result.replacements


# --------------------------------------------------------------------------
# TOML
# --------------------------------------------------------------------------


def test_toml_basic_strings_are_escaped_and_document_is_equal() -> None:
    src = f'a = "x{LRE}y{PDF}"\nb = "p{ZWSP}q"\nc = """m{LRM}n"""\n'
    result = esc.rewrite_toml("t.toml", src)
    assert result.rewritten == (
        'a = "x\\u202ay\\u202c"\nb = "p\\u200bq"\nc = """m\\u200en"""\n'
    )
    assert result.verified
    assert tomllib.loads(src) == tomllib.loads(result.rewritten)


def test_toml_literal_strings_and_comments_are_left_alone() -> None:
    src = f"a = 'x{RLO}'\nb = '''y{ZWSP}'''\n# c {RLO}\n"
    result = esc.rewrite_toml("t.toml", src)
    assert result.rewritten == src
    assert len(result.skipped) == 3


# --------------------------------------------------------------------------
# Rust
# --------------------------------------------------------------------------


def test_rust_strings_and_chars_are_escaped() -> None:
    src = f'let a = "x{ZWJ}y"; let b = \'{RLO}\'; let c = b"q{ZWJ}";\n'
    result = esc.rewrite_rust("t.rs", src)
    assert result.rewritten == (
        'let a = "x\\u{200d}y"; let b = \'\\u{202e}\'; let c = b"q\\xe2\\x80\\x8d";\n'
    )
    assert len(result.replacements) == 3


def test_rust_raw_strings_comments_and_lifetimes_are_handled() -> None:
    src = (
        f'let a = r"x{RLO}"; let d = r#"y"{ZWJ}"#;\n'
        f"// {RLO}\n/* {ZWJ} */\n"
        f"fn f<'a>(x: &'a str) {{ let s = \"z{RLO}\"; }}\n"
    )
    result = esc.rewrite_rust("t.rs", src)
    assert f'r"x{RLO}"' in result.rewritten
    assert f'r#"y"{ZWJ}"#' in result.rewritten
    assert f"// {RLO}" in result.rewritten
    assert f"/* {ZWJ} */" in result.rewritten
    assert '"z\\u{202e}"' in result.rewritten
    assert len(result.replacements) == 1
    assert len(result.skipped) == 4


# --------------------------------------------------------------------------
# Paths, diff, CLI
# --------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("rel", "expected"),
    [
        ("gloxi/tests/test_secretary.py", True),
        ("reports/protocol/tests/hostile.rs", True),
        ("privacy-gateway/bench/pg_bench/data/pii_cases.toml", True),
        ("sandro/conformance/test_rules.py", True),
        ("tools/test_bidi_sources.py", True),
        ("gloxi/src/gloxi/chat.py", False),
        ("tools/bidi_sources.py", False),
    ],
)
def test_is_test_path(rel: str, expected: bool) -> None:
    assert esc.is_test_path(rel) is expected


def test_split_lines_lf_does_not_split_on_unicode_separators() -> None:
    text = f"a{LS}b\nc{PS}\n"
    assert esc.split_lines_lf(text) == [f"a{LS}b\n", f"c{PS}\n"]


def test_diff_of_lines_with_raw_separators_applies_with_git(tmp_path: Path) -> None:
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    target = tmp_path / "tests" / "test_sep.py"
    target.parent.mkdir()
    target.write_text(f'x = "a{LS}b{RLO}"\n', encoding="utf-8")
    git(tmp_path, "add", ".")
    code, out, _ = run_cli("--enable", "--diff", "--root", str(tmp_path), "tests")
    assert code == 0
    patch = tmp_path / "p.diff"
    patch.write_text(out, encoding="utf-8")
    assert git(tmp_path, "apply", "--check", str(patch)).returncode == 0
    assert git(tmp_path, "apply", str(patch)).returncode == 0
    assert target.read_text(encoding="utf-8") == 'x = "a\\u2028b\\u202e"\n'


def test_cli_is_disabled_by_default(tmp_path: Path) -> None:
    code, out, _ = run_cli("--root", str(tmp_path))
    assert code == 0
    assert "disabled" in out


def test_cli_env_flag_enables(tmp_path: Path) -> None:
    code, out, _ = run_cli("--root", str(tmp_path), env={"VILNA_ESCAPE_INVISIBLE": "1"})
    assert code == 0
    assert "disabled" not in out


def _sample_tree(root: Path) -> Path:
    tests = root / "pkg" / "tests"
    tests.mkdir(parents=True)
    (tests / "test_a.py").write_text(f'x = "a{RLO}b{ZWSP}"\n', encoding="utf-8")
    (root / "pkg" / "mod.py").write_text(f'y = "{RLO}"\n', encoding="utf-8")
    return tests / "test_a.py"


def test_cli_report_and_check_exit_codes(tmp_path: Path) -> None:
    _sample_tree(tmp_path)
    code, out, _ = run_cli("--enable", "--root", str(tmp_path))
    assert code == 1
    assert "pkg/tests/test_a.py" in out
    assert "pkg/mod.py" not in out
    assert RLO not in out and ZWSP not in out
    code, _, _ = run_cli("--enable", "--check", "--root", str(tmp_path))
    assert code == 1
    code, out, _ = run_cli("--enable", "--root", str(tmp_path), "--all-files")
    assert code == 1
    assert "pkg/mod.py" in out


def test_cli_json_report_is_ascii_and_complete(tmp_path: Path) -> None:
    _sample_tree(tmp_path)
    code, out, _ = run_cli("--enable", "--root", str(tmp_path), "--format", "json")
    assert code == 1
    assert out.isascii()
    data = json.loads(out)
    assert data["rewritable"] == 2
    assert data["files"][0]["raw_bidi_before"] == 1


def test_cli_diff_does_not_modify_files(tmp_path: Path) -> None:
    target = _sample_tree(tmp_path)
    before = target.read_bytes()
    code, out, _ = run_cli("--enable", "--diff", "--root", str(tmp_path))
    assert code == 0
    assert out.startswith("--- a/pkg/tests/test_a.py\n+++ b/pkg/tests/test_a.py\n")
    assert '+x = "a\\u202eb\\u200b"' in out
    assert target.read_bytes() == before


def test_cli_write_rewrites_only_when_asked(tmp_path: Path) -> None:
    target = _sample_tree(tmp_path)
    code, _, _ = run_cli("--enable", "--write", "--root", str(tmp_path))
    assert code == 0
    assert target.read_text(encoding="utf-8") == 'x = "a\\u202eb\\u200b"\n'
    code, _, _ = run_cli("--enable", "--check", "--root", str(tmp_path))
    assert code == 0


def test_cli_missing_path_and_bad_limits_exit_2(tmp_path: Path) -> None:
    code, _, err = run_cli("--enable", "--root", str(tmp_path), "does-not-exist")
    assert code == 2
    assert "does not exist" in err
    code, _, _ = run_cli("--enable", "--root", str(tmp_path), "--max-files", "0")
    assert code == 2
    code, _, _ = run_cli("--enable", "--root", str(tmp_path / "missing"))
    assert code == 2


def test_cli_skips_files_over_the_size_limit(tmp_path: Path) -> None:
    target = _sample_tree(tmp_path)
    code, _, err = run_cli("--enable", "--root", str(tmp_path), "--max-file-bytes", "1")
    assert code == 0
    assert "too large" in err
    assert RLO in target.read_text(encoding="utf-8")


def test_tool_source_and_this_test_contain_no_raw_targets() -> None:
    for name in ("escape_invisible_d243.py", "test_no_raw_bidi_d243.py"):
        text = (TOOLS_DIR / name).read_text(encoding="utf-8")
        assert esc.count_raw(text) == 0, name


def test_no_network_modules_imported() -> None:
    source = (TOOLS_DIR / "escape_invisible_d243.py").read_text(encoding="utf-8")
    names = set()
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Import):
            names.update(alias.name.split(".")[0] for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            names.add(node.module.split(".")[0])
    assert not names & {
        "socket",
        "ssl",
        "http",
        "urllib",
        "requests",
        "ftplib",
        "smtplib",
    }


# --------------------------------------------------------------------------
# Repository
# --------------------------------------------------------------------------


def _repo_test_files() -> list[str]:
    proc = git(REPO_ROOT, "ls-files", "-z")
    if proc.returncode != 0:
        pytest.skip("not a git checkout")
    rels = [p for p in proc.stdout.split("\0") if p]
    return [
        p
        for p in rels
        if esc.is_test_path(p)
        and Path(p).suffix in esc.SUPPORTED_SUFFIXES
        and (REPO_ROOT / p).is_file()
        and not (REPO_ROOT / p).is_symlink()
    ]


def _read(rel: str) -> str | None:
    try:
        return (REPO_ROOT / rel).read_bytes().decode("utf-8")
    except UnicodeDecodeError:
        return None


def _raw_locations(*, bidi_only: bool) -> list[str]:
    pool = esc.BIDI_SET if bidi_only else esc.TARGET_CODEPOINTS
    found: list[str] = []
    for rel in _repo_test_files():
        text = _read(rel)
        if text is None:
            continue
        for lineno, line in enumerate(esc.split_lines_lf(text), start=1):
            for col, ch in enumerate(line, start=1):
                if ord(ch) in pool:
                    found.append(f"{rel}:{lineno}:{col} {esc.fmt_cp(ord(ch))}")
    return found


def test_rewriter_keeps_python_ast_and_toml_values_of_repo_tests() -> None:
    for rel in _repo_test_files():
        text = _read(rel)
        if text is None or esc.count_raw(text) == 0:
            continue
        result = esc.rewrite_text(rel, text)
        assert result.verified, f"{rel}: {result.verify_error}"
        assert not result.skipped, f"{rel}: {[s.reason for s in result.skipped]}"
        if rel.endswith(".py"):
            assert ast.dump(ast.parse(text)) == ast.dump(ast.parse(result.rewritten)), (
                rel
            )
            assert py_values(text) == py_values(result.rewritten), rel
        elif rel.endswith(".toml"):
            assert tomllib.loads(text) == tomllib.loads(result.rewritten), rel
        assert esc.count_raw(result.rewritten) == 0, rel


def test_rewriter_diff_for_repo_applies_cleanly(tmp_path: Path) -> None:
    code, out, _ = run_cli("--enable", "--diff", "--root", str(REPO_ROOT))
    assert code == 0
    if not out:
        return
    dirty = git(
        REPO_ROOT, "status", "--porcelain", "--untracked-files=no"
    ).stdout.strip()
    if dirty:
        pytest.skip("working tree has modifications")
    patch = tmp_path / "repo.diff"
    patch.write_text(out, encoding="utf-8")
    proc = git(REPO_ROOT, "apply", "--check", str(patch))
    assert proc.returncode == 0, proc.stderr


@pytest.mark.xfail(strict=True, reason=XFAIL_BIDI)
def test_no_raw_bidi_controls_in_test_files() -> None:
    found = _raw_locations(bidi_only=True)
    assert not found, f"{len(found)} raw BiDi control(s): " + ", ".join(found[:10])


@pytest.mark.xfail(strict=True, reason=XFAIL_INVISIBLE)
def test_no_raw_invisible_characters_in_test_files() -> None:
    found = _raw_locations(bidi_only=False)
    assert not found, f"{len(found)} raw BiDi/invisible character(s): " + ", ".join(
        found[:10]
    )
