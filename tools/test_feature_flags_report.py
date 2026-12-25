#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Tests for tools/feature_flags_report.py on small made-up source and documentation trees."""

from __future__ import annotations

import importlib.util
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

TOOL = Path(__file__).resolve().parent / "feature_flags_report.py"
REPO = TOOL.parent.parent
_spec = importlib.util.spec_from_file_location("feature_flags_report", TOOL)
ffr = importlib.util.module_from_spec(_spec)
sys.modules["feature_flags_report"] = ffr
_spec.loader.exec_module(ffr)

CONFIG = """\
# SPDX-License-Identifier: GPL-3.0-or-later
import os
from dataclasses import dataclass, field

DEFAULT_URL = "http://127.0.0.1:9000/v1"


def _table(data, name, path):
    return data.get(name, {})


def _get(env, env_name, table, key, default):
    return env.get(env_name) or table.get(key) or default


@dataclass(frozen=True)
class Settings:
    tools_enabled: bool = True
    demo_level: int = 3
    extra: str = field(default="x")


def load_settings(data, env=None):
    env = os.environ if env is None else env
    local = _table(data, "local", None)
    tools = _table(data, "tools", None)
    url_default = DEFAULT_URL
    url = _get(env, "GLOXI_DEMO_LOCAL_URL", local, "url", url_default)
    return Settings(
        tools_enabled=_get(env, "GLOXI_DEMO_TOOLS", tools, "enabled", True),
    ), url, _get(env, "", tools, "level", 3), data.get("title")
"""

FLAGS = """\
# SPDX-License-Identifier: GPL-3.0-or-later
import os

FLAG_ENV = "GLOXI_DEMO_NEWS"
NAMES = ("GLOXI_DEMO_PAIR_A", "VILNA_PAIR_B")
OTHER = "SOMETHING_ELSE"


def news_enabled(env=None):
    env = os.environ if env is None else env
    raw = env.get(FLAG_ENV)
    if not isinstance(raw, str):
        return False
    return raw.strip().lower() in {"1", "true", "yes", "on"}


def log_path():
    return os.environ.get("GLOXI_DEMO_LOG")


def pairs(env):
    return [env.get(n) for n in NAMES]


def direct():
    if "GLOXI_DEMO_DIRECT" in os.environ:
        return os.environ["GLOXI_DEMO_DIRECT"]
    return os.getenv("GLOXI_DEMO_GETENV", "fallback")


def unrelated(table):
    return table.get("GLOXI_DEMO_NOT_ENV"), OTHER
"""

DOCS_HELP = """\
# Help

Set `GLOXI_DEMO_TOOLS=0` to turn the tools off. In the file: `[tools] enabled = true`.

```toml
[local]
url = "http://127.0.0.1:9000/v1"
```
"""

DOCS_DEV = """\
# Decision

`GLOXI_DEMO_NEWS` turns the news on. `[tools] level` is 3.
"""


def run(*args: str, env: dict | None = None, cwd: Path | None = None):
    e = {k: v for k, v in os.environ.items() if k != "VILNA_FEATURE_FLAGS_REPORT"}
    e.update(env or {})
    return subprocess.run(
        [sys.executable, str(TOOL), *args],
        capture_output=True,
        text=True,
        env=e,
        timeout=120,
        cwd=cwd,
    )


class TreeCase(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.src = self.root / "src"
        self.docs = self.root / "docs"
        self.src.mkdir()
        self.docs.mkdir()
        (self.docs / "adr").mkdir()
        self.write(self.src / "config.py", CONFIG)
        self.write(self.src / "flags.py", FLAGS)
        self.write(self.docs / "help-vilna.md", DOCS_HELP)
        self.write(self.docs / "adr" / "0001-demo.md", DOCS_DEV)

    def tearDown(self) -> None:
        self.tmp.cleanup()

    @staticmethod
    def write(path: Path, text: str) -> None:
        path.write_text(text, encoding="utf-8")

    def report(self, *extra: str) -> dict:
        args = [
            "--enable",
            "--repo",
            str(self.root),
            "--src-dir",
            str(self.src),
            "--format",
            "json",
        ]
        args += ["--docs-dir", str(self.docs), *extra]
        done = run(*args)
        self.assertIn(done.returncode, (0, 1), done.stderr)
        return json.loads(done.stdout)

    def entries(self, data: dict) -> dict[tuple[str, str], dict]:
        return {(e["kind"], e["name"]): e for e in data["entries"]}


class FlagTests(TreeCase):
    def test_off_by_default(self) -> None:
        done = run("--src-dir", str(self.src))
        self.assertEqual(done.returncode, 2)
        self.assertIn("feature_flags_report is off", done.stderr)
        self.assertEqual(done.stdout, "")

    def test_env_flag_values(self) -> None:
        for value, code in (("1", 0), ("0", 2), ("", 2), ("yes", 2), ("true", 2)):
            with self.subTest(value=value):
                done = run("--src-dir", str(self.src), env={"VILNA_FEATURE_FLAGS_REPORT": value})
                self.assertEqual(done.returncode, code, done.stderr)

    def test_enable_option(self) -> None:
        done = run("--enable", "--src-dir", str(self.src), "--docs-dir", str(self.docs))
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertTrue(done.stdout.startswith("# Gloxi feature flags and settings"))

    def test_help_works_without_flag(self) -> None:
        done = run("--help")
        self.assertEqual(done.returncode, 0)
        self.assertIn("--strict", done.stdout)

    def test_unknown_option(self) -> None:
        done = run("--enable", "--no-such-option")
        self.assertEqual(done.returncode, 2)

    def test_bad_format(self) -> None:
        done = run("--enable", "--format", "xml")
        self.assertEqual(done.returncode, 2)


class ExtractionTests(TreeCase):
    def test_env_reads(self) -> None:
        found = self.entries(self.report())
        for name in (
            "GLOXI_DEMO_LOCAL_URL",
            "GLOXI_DEMO_TOOLS",
            "GLOXI_DEMO_NEWS",
            "GLOXI_DEMO_PAIR_A",
            "VILNA_PAIR_B",
            "GLOXI_DEMO_LOG",
            "GLOXI_DEMO_DIRECT",
            "GLOXI_DEMO_GETENV",
        ):
            with self.subTest(name=name):
                self.assertIn(("env", name), found)
        self.assertNotIn(("env", "GLOXI_DEMO_NOT_ENV"), found)
        self.assertNotIn(("env", "SOMETHING_ELSE"), found)

    def test_env_defaults(self) -> None:
        found = self.entries(self.report())
        self.assertEqual(found[("env", "GLOXI_DEMO_TOOLS")]["default"], "True")
        self.assertEqual(found[("env", "GLOXI_DEMO_TOOLS")]["type"], "bool")
        self.assertEqual(
            found[("env", "GLOXI_DEMO_LOCAL_URL")]["default"], "'http://127.0.0.1:9000/v1'"
        )
        self.assertEqual(found[("env", "GLOXI_DEMO_NEWS")]["default"], "False")
        self.assertEqual(found[("env", "GLOXI_DEMO_LOG")]["default"], "unset")
        self.assertEqual(found[("env", "GLOXI_DEMO_DIRECT")]["default"], "unset")
        self.assertEqual(found[("env", "GLOXI_DEMO_GETENV")]["default"], "'fallback'")

    def test_settings(self) -> None:
        found = self.entries(self.report())
        self.assertEqual(found[("setting", "[tools] enabled")]["default"], "True")
        self.assertEqual(found[("setting", "[tools] enabled")]["env"], ["GLOXI_DEMO_TOOLS"])
        self.assertEqual(found[("setting", "[tools] level")]["default"], "3")
        self.assertEqual(found[("setting", "[tools] level")]["env"], [])
        self.assertEqual(found[("setting", "[local] url")]["type"], "str")
        self.assertIn(("setting", "title"), found)

    def test_dataclass_fields_not_duplicated(self) -> None:
        found = self.entries(self.report())
        # tools_enabled repeats [tools] enabled; demo_level and extra are new settings.
        self.assertNotIn(("setting", "tools_enabled"), found)
        self.assertEqual(found[("setting", "demo_level")]["default"], "3")
        self.assertEqual(found[("setting", "extra")]["default"], "'x'")

    def test_sources_have_lines(self) -> None:
        found = self.entries(self.report())
        sources = found[("env", "GLOXI_DEMO_NEWS")]["sources"]
        self.assertEqual(len(sources), 1)
        path, _, line = sources[0].rpartition(":")
        self.assertTrue(path.endswith("flags.py"))
        self.assertEqual(FLAGS.splitlines()[int(line) - 1].strip(), "raw = env.get(FLAG_ENV)")

    def test_sources_merged(self) -> None:
        self.write(self.src / "more.py", 'import os\nX = os.environ.get("GLOXI_DEMO_NEWS", "")\n')
        found = self.entries(self.report())
        self.assertEqual(len(found[("env", "GLOXI_DEMO_NEWS")]["sources"]), 2)
        self.assertEqual(found[("env", "GLOXI_DEMO_NEWS")]["default"], "False")

    def test_order_is_deterministic(self) -> None:
        first = self.report()
        second = self.report()
        self.assertEqual(first, second)
        kinds = [e["kind"] for e in first["entries"]]
        self.assertEqual(kinds, sorted(kinds, key=lambda k: k != "env"))
        envs = [e["name"] for e in first["entries"] if e["kind"] == "env"]
        self.assertEqual(envs, sorted(envs))

    def test_subfolders_are_scanned(self) -> None:
        (self.src / "pkg").mkdir()
        self.write(self.src / "pkg" / "deep.py", 'import os\nos.getenv("GLOXI_DEMO_DEEP")\n')
        self.assertIn(("env", "GLOXI_DEMO_DEEP"), self.entries(self.report()))


class DocsTests(TreeCase):
    def test_env_documented(self) -> None:
        found = self.entries(self.report())
        self.assertTrue(found[("env", "GLOXI_DEMO_TOOLS")]["documented"])
        self.assertEqual(
            found[("env", "GLOXI_DEMO_TOOLS")]["docs"],
            [{"path": "docs/help-vilna.md", "category": "help"}],
        )
        self.assertEqual(
            found[("env", "GLOXI_DEMO_NEWS")]["docs"],
            [{"path": "docs/adr/0001-demo.md", "category": "developer"}],
        )
        self.assertFalse(found[("env", "GLOXI_DEMO_LOG")]["documented"])

    def test_env_name_is_whole_word(self) -> None:
        self.write(self.docs / "help-vilna.md", "`GLOXI_DEMO_TOOLS_EXTRA`\n")
        self.write(self.docs / "adr" / "0001-demo.md", "nothing here\n")
        found = self.entries(self.report())
        self.assertFalse(found[("env", "GLOXI_DEMO_TOOLS")]["documented"])
        self.assertFalse(found[("env", "GLOXI_DEMO_NEWS")]["documented"])

    def test_setting_documented_by_section(self) -> None:
        found = self.entries(self.report())
        self.assertTrue(found[("setting", "[tools] enabled")]["documented"])
        self.assertTrue(found[("setting", "[local] url")]["documented"])
        self.assertTrue(found[("setting", "[tools] level")]["documented"])

    def test_setting_same_key_other_section(self) -> None:
        self.write(self.docs / "help-vilna.md", "`[memory] enabled` is on.\n")
        self.write(self.docs / "adr" / "0001-demo.md", "[local]\nlevel = 3\n")
        found = self.entries(self.report())
        self.assertFalse(found[("setting", "[tools] enabled")]["documented"])
        self.assertFalse(found[("setting", "[tools] level")]["documented"])

    def test_setting_key_in_block(self) -> None:
        self.write(self.docs / "help-vilna.md", "```toml\n[tools]\n# enabled = true\n```\n")
        self.assertTrue(self.entries(self.report())[("setting", "[tools] enabled")]["documented"])

    def test_categories(self) -> None:
        self.assertEqual(ffr.category("docs/help-vilna.uk.md"), "help")
        self.assertEqual(ffr.category("docs/getting-started.es.md"), "help")
        self.assertEqual(ffr.category("docs/adr/0001-x.md"), "developer")
        self.assertEqual(ffr.category("docs/benchmarks.md"), "developer")
        self.assertEqual(ffr.category("gloxi/README.md"), "user")
        self.assertEqual(ffr.category("mcp/demo/README.md"), "user")

    def test_several_docs_dirs(self) -> None:
        other = self.root / "more-docs"
        other.mkdir()
        self.write(other / "README.md", "Use `GLOXI_DEMO_LOG=/tmp/x`.\n")
        data = self.report("--docs-dir", str(other))
        found = self.entries(data)
        self.assertTrue(found[("env", "GLOXI_DEMO_LOG")]["documented"])
        self.assertEqual(data["documents_read"], 3)

    def test_no_docs(self) -> None:
        empty = self.root / "empty-docs"
        empty.mkdir()
        done = run("--enable", "--src-dir", str(self.src), "--docs-dir", str(empty))
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertIn("no documentation files found", done.stdout)
        self.assertIn("Documents read: 0", done.stdout)

    def test_missing_docs_dir(self) -> None:
        done = run("--enable", "--src-dir", str(self.src), "--docs-dir", str(self.root / "nope"))
        self.assertEqual(done.returncode, 2)
        self.assertIn("does not exist", done.stderr)


class OutputTests(TreeCase):
    def markdown(self, *extra: str) -> str:
        done = run(
            "--enable",
            "--repo",
            str(self.root),
            "--src-dir",
            str(self.src),
            "--docs-dir",
            str(self.docs),
            *extra,
        )
        self.assertEqual(done.returncode, 0, done.stderr)
        return done.stdout

    def test_markdown_table(self) -> None:
        out = self.markdown()
        lines = out.splitlines()
        self.assertEqual(lines[2], "| Kind | Name | Default | Type | Source | Documented |")
        self.assertIn("| env | `GLOXI_DEMO_TOOLS` | `True` | bool |", out)
        self.assertIn("| setting | `[tools] enabled` | `True` | bool |", out)
        self.assertIn("yes: docs/help-vilna.md (help)", out)
        self.assertIn("## Summary", out)

    def test_markdown_summary_counts(self) -> None:
        data = self.report()
        out = self.markdown()
        s = data["summary"]
        self.assertEqual(s["all"]["total"], s["env"]["total"] + s["setting"]["total"])
        self.assertEqual(s["all"]["total"], s["all"]["documented"] + s["all"]["undocumented"])
        row = (
            f"| all | {s['all']['total']} | {s['all']['documented']} | {s['all']['undocumented']} |"
        )
        self.assertIn(row, out)

    def test_json_output(self) -> None:
        data = self.report()
        self.assertEqual(set(data), {"entries", "summary", "documents_read", "notes"})
        self.assertEqual(data["documents_read"], 2)
        self.assertEqual(data["notes"], [])

    def test_text_output(self) -> None:
        out = self.markdown("--format", "text")
        self.assertIn("env\tGLOXI_DEMO_TOOLS\tTrue\t", out)
        self.assertIn("total ", out)

    def test_pipe_in_default_is_escaped(self) -> None:
        self.write(self.src / "pipe.py", 'import os\nos.environ.get("GLOXI_DEMO_PIPE", "a|b")\n')
        out = self.markdown()
        rows = [line for line in out.splitlines() if "GLOXI_DEMO_PIPE" in line]
        self.assertEqual(len(rows), 1)
        self.assertIn("a\\|b", rows[0])
        self.assertEqual(rows[0].replace("\\|", "").count("|"), 7)

    def test_undocumented_only(self) -> None:
        out = self.markdown("--undocumented-only")
        self.assertNotIn("`GLOXI_DEMO_TOOLS`", out)
        self.assertIn("`GLOXI_DEMO_LOG`", out)


class StrictTests(TreeCase):
    def test_strict_fails_with_undocumented(self) -> None:
        done = run("--enable", "--src-dir", str(self.src), "--docs-dir", str(self.docs), "--strict")
        self.assertEqual(done.returncode, 1)
        self.assertIn("# Gloxi feature flags and settings", done.stdout)

    def test_check_alias(self) -> None:
        done = run("--enable", "--src-dir", str(self.src), "--docs-dir", str(self.docs), "--check")
        self.assertEqual(done.returncode, 1)

    def test_default_is_zero_with_undocumented(self) -> None:
        done = run("--enable", "--src-dir", str(self.src), "--docs-dir", str(self.docs))
        self.assertEqual(done.returncode, 0)

    def test_strict_passes_when_all_documented(self) -> None:
        names = []
        for e in self.report()["entries"]:
            if e["kind"] == "env" or e["name"].startswith("["):
                names.append(f"`{e['name']}`")
            else:
                names.append(f"{e['name']} = 1")
        self.write(self.docs / "all.md", "\n".join(names) + "\n")
        done = run("--enable", "--src-dir", str(self.src), "--docs-dir", str(self.docs), "--strict")
        self.assertEqual(done.returncode, 0, done.stdout)

    def test_strict_off_without_flag(self) -> None:
        done = run("--src-dir", str(self.src), "--strict")
        self.assertEqual(done.returncode, 2)


class HostileTests(TreeCase):
    def cli(self, *extra: str):
        return run("--enable", "--src-dir", str(self.src), "--docs-dir", str(self.docs), *extra)

    def test_missing_src(self) -> None:
        done = run("--enable", "--src-dir", str(self.root / "missing"))
        self.assertEqual(done.returncode, 2)
        self.assertIn("does not exist", done.stderr)

    def test_empty_tree(self) -> None:
        empty = self.root / "empty"
        empty.mkdir()
        done = run("--enable", "--src-dir", str(empty), "--docs-dir", str(self.docs), "--strict")
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertIn("| all | 0 | 0 | 0 | 0 |", done.stdout)

    def test_src_is_symlink(self) -> None:
        link = self.root / "link-src"
        link.symlink_to(self.src, target_is_directory=True)
        done = run("--enable", "--src-dir", str(link))
        self.assertEqual(done.returncode, 2)
        self.assertIn("symbolic link", done.stderr)

    def test_symlinked_file_is_skipped(self) -> None:
        outside = self.root / "outside.py"
        self.write(outside, 'import os\nos.getenv("GLOXI_DEMO_OUTSIDE")\n')
        (self.src / "linked.py").symlink_to(outside)
        done = self.cli()
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertNotIn("GLOXI_DEMO_OUTSIDE", done.stdout)
        self.assertIn("symbolic link", done.stdout)

    def test_symlinked_folder_is_skipped(self) -> None:
        outside = self.root / "outside-dir"
        outside.mkdir()
        self.write(outside / "o.py", 'import os\nos.getenv("GLOXI_DEMO_OUTSIDE_DIR")\n')
        (self.src / "linked-dir").symlink_to(outside, target_is_directory=True)
        done = self.cli()
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertNotIn("GLOXI_DEMO_OUTSIDE_DIR", done.stdout)

    def test_symlink_loop(self) -> None:
        (self.src / "loop").symlink_to(self.src, target_is_directory=True)
        done = self.cli()
        self.assertEqual(done.returncode, 0, done.stderr)

    @unittest.skipUnless(hasattr(os, "mkfifo"), "needs FIFOs")
    def test_fifo_is_skipped(self) -> None:
        os.mkfifo(self.src / "pipe.py")
        done = self.cli()
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertIn("not a regular file", done.stdout)

    @unittest.skipUnless(hasattr(os, "mkfifo"), "needs FIFOs")
    def test_src_is_fifo(self) -> None:
        fifo = self.root / "fifo"
        os.mkfifo(fifo)
        done = run("--enable", "--src-dir", str(fifo))
        self.assertEqual(done.returncode, 2)

    def test_oversized_file_is_skipped(self) -> None:
        with (self.src / "big.py").open("wb") as fh:
            fh.write(b'import os\nos.getenv("GLOXI_DEMO_BIG")\n')
            fh.truncate(ffr.MAX_PY_BYTES + 1)
        done = self.cli()
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertNotIn("GLOXI_DEMO_BIG", done.stdout)
        self.assertIn("larger than", done.stdout)

    def test_oversized_doc_is_skipped(self) -> None:
        with (self.docs / "big.md").open("wb") as fh:
            fh.write(b"`GLOXI_DEMO_LOG`\n")
            fh.truncate(ffr.MAX_DOC_BYTES + 1)
        data = self.report()
        self.assertFalse(self.entries(data)[("env", "GLOXI_DEMO_LOG")]["documented"])
        self.assertTrue(any("larger than" in n for n in data["notes"]))

    def test_not_utf8_is_skipped(self) -> None:
        (self.src / "latin.py").write_bytes(
            b'import os\n# \xff\xfe\nos.getenv("GLOXI_DEMO_LATIN")\n'
        )
        done = self.cli()
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertNotIn("GLOXI_DEMO_LATIN", done.stdout)
        self.assertIn("not UTF-8", done.stdout)

    def test_nul_byte_is_skipped(self) -> None:
        (self.src / "nul.py").write_bytes(b'import os\n\x00\nos.getenv("GLOXI_DEMO_NUL")\n')
        done = self.cli()
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertNotIn("GLOXI_DEMO_NUL", done.stdout)
        self.assertIn("NUL", done.stdout)

    def test_syntax_error_is_skipped(self) -> None:
        self.write(self.src / "broken.py", 'import os\ndef (:\nos.getenv("GLOXI_DEMO_BROKEN")\n')
        done = self.cli()
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertNotIn("GLOXI_DEMO_BROKEN", done.stdout)
        self.assertIn("cannot parse", done.stdout)
        self.assertIn("`GLOXI_DEMO_TOOLS`", done.stdout)

    def test_deeply_nested_expression(self) -> None:
        text = "import os\nx = " + "(" * 3000 + "1" + ")" * 3000
        text += '\nos.getenv("GLOXI_DEMO_NESTED")\n'
        self.write(self.src / "nested.py", text)
        done = self.cli()
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertIn("`GLOXI_DEMO_TOOLS`", done.stdout)

    def test_deep_nesting_limit(self) -> None:
        text = "x = " + "not " * 200 + "True\nimport os\nos.getenv('GLOXI_DEMO_DEEP_AST')\n"
        self.write(self.src / "deep_ast.py", text)
        done = self.cli()
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertNotIn("GLOXI_DEMO_DEEP_AST", done.stdout)
        self.assertIn("nested deeper", done.stdout)

    def test_deep_folders(self) -> None:
        folder = self.src
        for i in range(ffr.MAX_DIR_DEPTH + 3):
            folder = folder / f"d{i}"
            folder.mkdir()
        self.write(folder / "deep.py", 'import os\nos.getenv("GLOXI_DEMO_TOO_DEEP")\n')
        done = self.cli()
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertNotIn("GLOXI_DEMO_TOO_DEEP", done.stdout)
        self.assertIn("deeper than", done.stdout)

    def test_too_many_docs_dirs(self) -> None:
        args = ["--enable", "--src-dir", str(self.src)]
        for _ in range(ffr.MAX_DOCS_DIRS + 1):
            args += ["--docs-dir", str(self.docs)]
        done = run(*args)
        self.assertEqual(done.returncode, 2)

    def test_bom_is_read(self) -> None:
        (self.src / "bom.py").write_bytes(b'\xef\xbb\xbfimport os\nos.getenv("GLOXI_DEMO_BOM")\n')
        self.assertIn(("env", "GLOXI_DEMO_BOM"), self.entries(self.report()))

    def test_sources_are_not_executed(self) -> None:
        marker = self.root / "executed"
        self.write(
            self.src / "evil.py",
            f'import os\nopen({str(marker)!r}, "w").close()\nos.getenv("GLOXI_DEMO_EVIL")\n',
        )
        found = self.entries(self.report())
        self.assertIn(("env", "GLOXI_DEMO_EVIL"), found)
        self.assertFalse(marker.exists())


class RealRepoTests(unittest.TestCase):
    def setUp(self) -> None:
        if not (REPO / "gloxi" / "src" / "gloxi" / "config.py").is_file():
            self.skipTest("not run from the repository")

    def test_real_repository(self) -> None:
        done = run("--enable", "--repo", str(REPO), "--format", "json")
        self.assertEqual(done.returncode, 0, done.stderr)
        data = json.loads(done.stdout)
        found = {(e["kind"], e["name"]): e for e in data["entries"]}
        self.assertIn(("env", "GLOXI_TOOLS"), found)
        self.assertIn(("setting", "[tools] enabled"), found)
        self.assertEqual(found[("setting", "[tools] enabled")]["default"], "True")
        self.assertTrue(found[("env", "GLOXI_TOOLS")]["documented"])
        self.assertGreater(data["summary"]["all"]["total"], 50)
        self.assertGreater(data["documents_read"], 10)

    def test_real_repository_markdown_twice_same(self) -> None:
        a = run("--enable", cwd=REPO)
        b = run("--enable", cwd=REPO)
        self.assertEqual(a.returncode, 0, a.stderr)
        self.assertEqual(a.stdout, b.stdout)


if __name__ == "__main__":
    unittest.main()
