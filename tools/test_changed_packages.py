#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Tests for tools/changed_packages.py (#820).

Most tests use a small invented package graph written to a temporary JSON
manifest; a few check the map of this repository as it is. No network, no
root, standard library only.
"""

from __future__ import annotations

import importlib.util
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
TOOL = HERE / "changed_packages.py"
REPO = HERE.parent

_spec = importlib.util.spec_from_file_location("changed_packages", TOOL)
assert _spec is not None and _spec.loader is not None
cp = importlib.util.module_from_spec(_spec)
sys.modules["changed_packages"] = cp
_spec.loader.exec_module(cp)

# An invented graph:
#   lib-core  <- app-one (build), lib-mid (runtime) <- app-two (runtime)
#   app-one recommends plugin-x; cycle: ring-a <-> ring-b
#   image disk-img uses pattern base-pattern, live-img uses disk-img
FIXTURE = {
    "packages": {
        "lib-core": {"sources": ["src/core", "packaging/lib-core"], "files": ["COPYING"]},
        "lib-mid": {"sources": ["src/mid"], "depends": ["lib-core"]},
        "app-one": {
            "sources": ["src/app"],
            "build": ["lib-core"],
            "recommends": ["plugin-x"],
            "files": ["COPYING", "art/icon.svg"],
        },
        "app-two": {"sources": ["src/two", "src/mid/extra"], "depends": ["lib-mid"]},
        "plugin-x": {"sources": ["src/plugin"]},
        "ring-a": {"sources": ["src/ring-a"], "depends": ["ring-b"]},
        "ring-b": {"sources": ["src/ring-b"], "depends": ["ring-a"]},
        "base-pattern": {"sources": ["packaging/pattern"], "depends": ["app-one", "app-two"]},
    },
    "images": {
        "disk-img": {"sources": ["images/disk"], "depends": ["base-pattern"]},
        "live-img": {"sources": ["images/live"], "depends": ["disk-img", "app-one"]},
    },
    "shared": ["build-ci/", "make.cfg"],
    "ignored": ["manual/", "README.txt"],
}
ALL_PACKAGES = sorted(FIXTURE["packages"])
ALL_IMAGES = sorted(FIXTURE["images"])


class Base(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory(prefix="changed-packages-test-")
        self.tmp = Path(self._tmp.name)
        self.manifest = self.tmp / "map.json"
        self.manifest.write_text(json.dumps(FIXTURE), encoding="utf-8")

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def run_tool(
        self,
        *args: str,
        stdin: bytes = b"",
        env: dict[str, str] | None = None,
        fixture: bool = True,
    ) -> subprocess.CompletedProcess[bytes]:
        cmd = [sys.executable, str(TOOL), *args]
        if fixture:
            cmd += ["--manifest", str(self.manifest)]
        full_env = {"PATH": os.environ.get("PATH", ""), "LC_ALL": "C.UTF-8"}
        if env:
            full_env.update(env)
        return subprocess.run(cmd, input=stdin, capture_output=True, env=full_env, timeout=120)

    def select(self, *paths: str, extra: tuple[str, ...] = ()) -> dict:
        proc = self.run_tool("--enable", "--format", "json", *extra, *paths)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        return json.loads(proc.stdout)


class FixtureGraphTests(Base):
    def test_leaf_change_adds_transitive_dependents(self) -> None:
        out = self.select("src/core/lib.c")
        self.assertFalse(out["all"])
        self.assertEqual(out["changed"], ["lib-core"])
        self.assertEqual(
            out["packages"], ["app-one", "app-two", "base-pattern", "lib-core", "lib-mid"]
        )
        self.assertEqual(out["images"], ["disk-img", "live-img"])

    def test_dependents_field_lists_only_added_units(self) -> None:
        out = self.select("src/mid/x.py")
        self.assertEqual(out["changed"], ["lib-mid"])
        self.assertEqual(out["dependents"], ["app-two", "base-pattern", "disk-img", "live-img"])

    def test_build_deps_only(self) -> None:
        out = self.select("src/core/lib.c", extra=("--deps", "build"))
        self.assertEqual(out["packages"], ["app-one", "lib-core"])
        self.assertEqual(out["images"], [])

    def test_recommends_only_with_deps_all(self) -> None:
        self.assertEqual(self.select("src/plugin/p.py")["packages"], ["plugin-x"])
        self.assertIn(
            "app-one", self.select("src/plugin/p.py", extra=("--deps", "all"))["packages"]
        )

    def test_cycle_terminates_and_includes_both(self) -> None:
        out = self.select("src/ring-a/r.py")
        self.assertEqual(out["packages"], ["ring-a", "ring-b"])
        self.assertEqual(out["images"], [])

    def test_nested_sources_belong_to_every_matching_folder(self) -> None:
        out = self.select("src/mid/extra/data.txt", extra=("--no-images",))
        self.assertEqual(out["changed"], ["app-two", "lib-mid"])

    def test_shared_file_feeds_several_packages(self) -> None:
        out = self.select("COPYING", extra=("--no-images",))
        self.assertEqual(out["changed"], ["app-one", "lib-core"])
        self.assertIn("app-two", out["packages"])

    def test_packaging_folder_maps_to_package(self) -> None:
        out = self.select("packaging/lib-core/lib-core.spec", extra=("--deps", "build"))
        self.assertEqual(out["changed"], ["lib-core"])

    def test_image_description_change_rebuilds_dependent_images(self) -> None:
        out = self.select("images/disk/disk.kiwi")
        self.assertEqual(out["packages"], [])
        self.assertEqual(out["images"], ["disk-img", "live-img"])

    def test_prefix_match_is_by_path_component(self) -> None:
        out = self.select("src/core-other/file.c")
        self.assertTrue(out["all"])
        self.assertEqual(out["reasons"], {"src/core-other/file.c": "unknown path: build all"})

    def test_unknown_path_means_build_all(self) -> None:
        out = self.select("src/app/a.py", "new-folder/thing.txt")
        self.assertTrue(out["all"])
        self.assertEqual(out["packages"], ALL_PACKAGES)
        self.assertEqual(out["images"], ALL_IMAGES)

    def test_shared_build_input_means_build_all(self) -> None:
        for path in ("build-ci/job.yml", "make.cfg"):
            with self.subTest(path=path):
                out = self.select(path)
                self.assertTrue(out["all"])
                self.assertEqual(out["reasons"][path], "shared build input: build all")

    def test_ignored_paths_need_no_build(self) -> None:
        out = self.select("manual/intro.md", "README.txt")
        self.assertFalse(out["all"])
        self.assertEqual(out["packages"], [])
        self.assertEqual(out["images"], [])
        self.assertEqual([p["kind"] for p in out["paths"]], ["ignored", "ignored"])

    def test_ignored_plus_mapped_keeps_mapped(self) -> None:
        out = self.select("manual/intro.md", "src/plugin/p.py")
        self.assertEqual(out["packages"], ["plugin-x"])

    def test_empty_input_builds_all_by_default(self) -> None:
        proc = self.run_tool("--enable", "--format", "json", stdin=b"")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        out = json.loads(proc.stdout)
        self.assertTrue(out["all"])
        self.assertEqual(out["packages"], ALL_PACKAGES)

    def test_empty_input_can_mean_nothing(self) -> None:
        proc = self.run_tool("--enable", "--format", "json", "--empty-means-none", stdin=b"\n\n")
        out = json.loads(proc.stdout)
        self.assertFalse(out["all"])
        self.assertEqual(out["packages"], [])

    def test_no_images_drops_images_even_for_all(self) -> None:
        out = self.select("unknown/x", extra=("--no-images",))
        self.assertTrue(out["all"])
        self.assertEqual(out["images"], [])
        self.assertEqual(out["packages"], ALL_PACKAGES)

    def test_paths_are_normalised_and_deduplicated(self) -> None:
        out = self.select("./src/plugin/p.py", "src//plugin/./p.py", "src/plugin/")
        self.assertEqual([p["path"] for p in out["paths"]], ["src/plugin/p.py", "src/plugin"])
        self.assertEqual(out["packages"], ["plugin-x"])


class InputTests(Base):
    def test_switched_off_by_default(self) -> None:
        proc = self.run_tool("src/core/a.c")
        self.assertEqual(proc.returncode, 2)
        self.assertIn(b"switched off", proc.stderr)
        self.assertEqual(proc.stdout, b"")

    def test_env_flag_enables(self) -> None:
        proc = self.run_tool("src/plugin/p.py", env={"VILNA_CHANGED_PACKAGES": "1"})
        self.assertEqual(proc.returncode, 0, proc.stderr)
        other = self.run_tool("src/plugin/p.py", env={"VILNA_CHANGED_PACKAGES": "true"})
        self.assertEqual(other.returncode, 2)

    def test_stdin_lines(self) -> None:
        proc = self.run_tool("--enable", stdin=b"src/plugin/p.py\r\nsrc/ring-b/x\n")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(
            proc.stdout.decode().splitlines(),
            ["all=false", "package plugin-x", "package ring-a", "package ring-b"],
        )

    def test_list_file(self) -> None:
        lst = self.tmp / "changed.txt"
        lst.write_text("src/plugin/p.py\n", encoding="utf-8")
        proc = self.run_tool("--enable", "--list", str(lst))
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn(b"package plugin-x", proc.stdout)

    def test_null_separated_list(self) -> None:
        proc = self.run_tool("--enable", "--null", stdin=b"src/plugin/a\0src/ring-a/b\0")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn(b"package ring-b", proc.stdout)

    def test_name_status_input_uses_both_sides_of_a_rename(self) -> None:
        data = b"M\tsrc/plugin/p.py\nR100\tsrc/core/old.c\tmanual/new.md\nD\tsrc/ring-a/gone\n"
        proc = self.run_tool("--enable", "--name-status", "--format", "json", stdin=data)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        out = json.loads(proc.stdout)
        self.assertEqual(out["changed"], ["lib-core", "plugin-x", "ring-a"])

    def test_bad_name_status_line_is_an_error(self) -> None:
        proc = self.run_tool("--enable", "--name-status", stdin=b"Z9\tsrc/plugin/p.py\n")
        self.assertEqual(proc.returncode, 2)

    def test_github_format(self) -> None:
        proc = self.run_tool("--enable", "--format", "github", "src/plugin/p.py")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        lines = proc.stdout.decode().splitlines()
        self.assertEqual(lines[0], "all=false")
        self.assertEqual(lines[1], 'packages=["plugin-x"]')
        self.assertEqual(lines[2], "images=[]")
        self.assertEqual(lines[3], "count=1")
        self.assertEqual(lines[4], "packages_lines<<CHANGED_PACKAGES_EOF")
        self.assertEqual(lines[5], "plugin-x")
        self.assertEqual(lines[6], "CHANGED_PACKAGES_EOF")

    def test_github_output_file(self) -> None:
        out = self.tmp / "gh_output"
        proc = self.run_tool(
            "--enable", "--format", "json", "--github-output", str(out), "unknown/x"
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        text = out.read_text(encoding="utf-8")
        self.assertIn("all=true\n", text)
        self.assertIn("count=10\n", text)

    def test_fail_if_all(self) -> None:
        self.assertEqual(self.run_tool("--enable", "--fail-if-all", "unknown/x").returncode, 1)
        self.assertEqual(self.run_tool("--enable", "--fail-if-all", "src/plugin/x").returncode, 0)

    def test_usage_errors(self) -> None:
        cases = [
            ("--enable", "--format", "xml", "src/plugin/x"),
            ("--enable", "--deps", "weak", "src/plugin/x"),
            ("--enable", "--head", "HEAD", "src/plugin/x"),
            ("--enable", "--null", "src/plugin/x"),
            ("--enable", "--list", "a", "src/plugin/x"),
            ("--enable", "--no-such-option"),
        ]
        for args in cases:
            with self.subTest(args=args):
                self.assertEqual(self.run_tool(*args).returncode, 2)

    def test_help_exits_zero(self) -> None:
        self.assertEqual(self.run_tool("--help").returncode, 0)

    def test_rejected_paths(self) -> None:
        bad = [
            "/etc/passwd",
            "../outside",
            "src/../../x",
            "src\\plugin\\x",
            "src/plugin/\tx",
            "a/" * 70 + "f",
            "x" * 5000,
            ".",
        ]
        for path in bad:
            with self.subTest(path=path[:40]):
                proc = self.run_tool("--enable", path)
                self.assertEqual(proc.returncode, 2, proc.stdout)

    def test_nul_bytes_in_line_list_are_rejected(self) -> None:
        proc = self.run_tool("--enable", stdin=b"src/plugin/p.py\0manual/x\n")
        self.assertEqual(proc.returncode, 2)
        self.assertIn(b"NUL", proc.stderr)

    def test_invalid_utf8_is_rejected(self) -> None:
        proc = self.run_tool("--enable", stdin=b"src/\xff\xfe\n")
        self.assertEqual(proc.returncode, 2)

    def test_symlink_list_file_is_rejected(self) -> None:
        real = self.tmp / "real.txt"
        real.write_text("src/plugin/p.py\n", encoding="utf-8")
        link = self.tmp / "link.txt"
        link.symlink_to(real)
        self.assertEqual(self.run_tool("--enable", "--list", str(link)).returncode, 2)

    def test_directory_and_fifo_list_files_are_rejected(self) -> None:
        self.assertEqual(self.run_tool("--enable", "--list", str(self.tmp)).returncode, 2)
        fifo = self.tmp / "fifo"
        os.mkfifo(fifo)
        self.assertEqual(self.run_tool("--enable", "--list", str(fifo)).returncode, 2)
        self.assertEqual(
            self.run_tool("--enable", "--list", str(self.tmp / "missing")).returncode, 2
        )

    def test_too_many_lines_are_rejected(self) -> None:
        data = b"\n".join([b"manual/x"] * (cp.MAX_LINES + 2))
        proc = self.run_tool("--enable", stdin=data)
        self.assertEqual(proc.returncode, 2)
        self.assertIn(b"lines", proc.stderr)

    def test_too_large_input_is_rejected(self) -> None:
        big = self.tmp / "big.txt"
        with big.open("wb") as fh:
            fh.truncate(cp.MAX_INPUT_BYTES + 1)
        self.assertEqual(self.run_tool("--enable", "--list", str(big)).returncode, 2)

    def test_bad_manifests_are_rejected(self) -> None:
        bad = [
            "{not json",
            "[]",
            json.dumps({"packages": {"a": {"depends": ["ghost"]}}}),
            json.dumps({"packages": {"a": []}}),
            json.dumps({"packages": {"a": {"sources": "src"}}}),
            json.dumps({"packages": {"a": {}}, "images": {"a": {}}}),
            json.dumps({"packages": {"a": {"sources": ["../x"]}}}),
        ]
        for i, text in enumerate(bad):
            with self.subTest(i=i):
                m = self.tmp / f"bad{i}.json"
                m.write_text(text, encoding="utf-8")
                proc = subprocess.run(
                    [sys.executable, str(TOOL), "--enable", "--manifest", str(m), "x"],
                    capture_output=True,
                    timeout=120,
                )
                self.assertEqual(proc.returncode, 2, proc.stdout)


class UnitTests(unittest.TestCase):
    def test_parse_tarballs_reads_keywords_and_positional(self) -> None:
        src = (
            "TARBALLS: dict = {\n"
            '  "one": Tarball("src/one", v, extra=(("LICENSE", "LICENSE"),)),\n'
            '  "two": Tarball("src/two", v, extra_folders=(("art/two", "a"),)),\n'
            '  "three": Tarball("src/three", v, (("A", "A"),), (("B", "b"),)),\n'
            "}\n"
        )
        got = cp.parse_tarballs(src)
        self.assertEqual(got["one"], {"folder": "src/one", "files": ["LICENSE"], "folders": []})
        self.assertEqual(got["two"]["folders"], ["art/two"])
        self.assertEqual(got["three"], {"folder": "src/three", "files": ["A"], "folders": ["B"]})

    def test_parse_tarballs_refuses_unknown_shapes(self) -> None:
        for src in ("X = 1\n", "TARBALLS = []\n", 'TARBALLS = {"a": dict()}\n', "TARBALLS = {\n"):
            with self.subTest(src=src), self.assertRaises(cp.InputError):
                cp.parse_tarballs(src)

    def test_spec_names_and_deps(self) -> None:
        text = (
            "Name:           demo\n"
            "BuildRequires:  %{python_module vilna-privacy-gateway}\n"
            "Requires:       other-pkg >= 1, (third if foo)\n"
            "Recommends:     soft-dep\n"
            "%package        agent\n"
            "%package -n     demo-extra\n"
            "Provides:       pattern() = demo_base\n"
        )
        names = cp.spec_names("demo", text)
        self.assertTrue({"demo", "demo-agent", "demo-extra"} <= names)
        deps = cp.spec_deps(text)
        self.assertIn("vilna-privacy-gateway", deps["build"])
        self.assertTrue({"other-pkg", "third"} <= deps["runtime"])
        self.assertEqual(deps["recommends"], {"soft-dep"})

    def test_match_unit_python_prefixes(self) -> None:
        owners = {
            "python-vilna-privacy-gateway": "python-vilna-privacy-gateway",
            "sandro-agent": "sandro",
        }
        self.assertEqual(
            cp._match_unit("python3-vilna-privacy-gateway", owners), "python-vilna-privacy-gateway"
        )
        self.assertEqual(
            cp._match_unit("vilna-privacy-gateway", owners), "python-vilna-privacy-gateway"
        )
        self.assertEqual(cp._match_unit("sandro-agent", owners), "sandro")
        self.assertIsNone(cp._match_unit("glibc", owners))

    def test_closure_handles_cycles_and_self_loops(self) -> None:
        rev = {"a": {"b"}, "b": {"c"}, "c": {"a", "c"}, "d": set()}
        self.assertEqual(cp.closure(["a"], rev), {"a", "b", "c"})
        cycles = cp.find_cycles(rev)
        self.assertTrue(any(set(c) >= {"a", "b", "c"} for c in cycles))


def _git(repo: Path, *args: str) -> str:
    env = {
        "PATH": os.environ.get("PATH", ""),
        "GIT_AUTHOR_NAME": "Test",
        "GIT_AUTHOR_EMAIL": "test@example.invalid",
        "GIT_COMMITTER_NAME": "Test",
        "GIT_COMMITTER_EMAIL": "test@example.invalid",
        "HOME": str(repo),
    }
    return subprocess.run(
        ["git", "-C", str(repo), *args], check=True, capture_output=True, text=True, env=env
    ).stdout.strip()


class RepositoryTests(Base):
    """The real repository map, read only."""

    def real(self, *args: str) -> subprocess.CompletedProcess[bytes]:
        return self.run_tool("--enable", "--repo", str(REPO), *args, fixture=False)

    def test_map_covers_every_package_and_finds_known_edges(self) -> None:
        proc = self.real("--show-map")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        m = json.loads(proc.stdout)
        dirs = sorted(p.name for p in (REPO / "obs" / "packages").iterdir() if p.is_dir())
        self.assertEqual(m["packages"], dirs)
        self.assertIn("python-vilna-privacy-gateway", m["depends_on"]["gloxi"]["build"])
        self.assertIn("sandro", m["depends_on"]["gloxi"]["runtime"])
        self.assertIn("vilna-mcp-installer", m["depends_on"]["vilna-installer"]["build"])
        self.assertIn("patterns-vilna", m["depends_on"]["Vilna"]["runtime"])
        self.assertIn("tik-osimage-Vilna", m["depends_on"]["Vilna-Live"]["runtime"])
        self.assertIn("reports/feedback", [f[0] for f in m["folders"]])

    def test_every_tracked_file_is_classified(self) -> None:
        files = _git(REPO, "ls-files", "-z").split("\0")
        rmap = cp.load_repo_map(REPO)
        unknown = sorted(f for f in files if f and cp.classify(f, rmap)[0] == "unknown")
        # Design sources that TARBALLS does not take, and obs/README.md, stay
        # unknown on purpose: they fall back to "build all".
        unexpected = [
            f
            for f in unknown
            if not f.startswith(("docs/design/logo/", "docs/design/plymouth/"))
            and f != "obs/README.md"
        ]
        self.assertEqual(unexpected, [])

    def test_real_selections(self) -> None:
        cases = {
            "mcp/files/src/x.py": {"vilna-mcp-files", "patterns-vilna"},
            "privacy-gateway/src/x.py": {"python-vilna-privacy-gateway", "gloxi"},
            "mcp/installer/src/x.py": {"vilna-mcp-installer", "vilna-installer"},
            "reports/feedback/src/x.py": {"vilna-feedback", "vilna-reportd"},
            "vilna-branding-none": set(),
        }
        for path, expected in cases.items():
            with self.subTest(path=path):
                proc = self.real("--format", "json", path)
                self.assertEqual(proc.returncode, 0, proc.stderr)
                out = json.loads(proc.stdout)
                if expected:
                    self.assertFalse(out["all"])
                    self.assertTrue(expected <= set(out["packages"]), out["packages"])
                    self.assertIn("Vilna-Live", out["images"])
                else:
                    self.assertTrue(out["all"])

    def test_real_shared_and_ignored(self) -> None:
        out = json.loads(self.real("--format", "json", "tools/check_spdx.py").stdout)
        self.assertFalse(out["all"])
        self.assertEqual(out["packages"], [])
        out = json.loads(self.real("--format", "json", ".github/workflows/obs.yml").stdout)
        self.assertTrue(out["all"])
        out = json.loads(self.real("--format", "json", "obs/packages/new-thing/x.spec").stdout)
        self.assertTrue(out["all"])
        out = json.loads(self.real("--format", "json", "LICENSE").stdout)
        self.assertIn("gloxi", out["packages"])
        self.assertIn("sandro", out["packages"])

    def test_git_mode_in_a_temporary_clone(self) -> None:
        clone = self.tmp / "repo"
        subprocess.run(
            ["git", "clone", "-q", "--shared", str(REPO), str(clone)], check=True, timeout=120
        )
        base = _git(clone, "rev-parse", "HEAD")
        (clone / "mcp" / "news" / "d259-probe.txt").write_text("x\n", encoding="utf-8")
        _git(clone, "add", "mcp/news/d259-probe.txt")
        _git(clone, "commit", "-q", "-m", "probe")
        proc = self.run_tool(
            "--enable", "--repo", str(clone), "--git", base, "--format", "json", fixture=False
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        out = json.loads(proc.stdout)
        self.assertEqual(out["changed"], ["vilna-mcp-news"])
        same = self.run_tool(
            "--enable", "--repo", str(clone), "--git", "HEAD", "--format", "json", fixture=False
        )
        self.assertTrue(json.loads(same.stdout)["all"])  # no changes: empty input
        bad = self.run_tool(
            "--enable", "--repo", str(clone), "--git", "--output=/tmp/x", fixture=False
        )
        self.assertEqual(bad.returncode, 2)
        missing = self.run_tool(
            "--enable", "--repo", str(clone), "--git", "no-such-rev", fixture=False
        )
        self.assertEqual(missing.returncode, 2)


if __name__ == "__main__":
    unittest.main()
