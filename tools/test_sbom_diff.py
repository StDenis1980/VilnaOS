#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Tests for tools/sbom_diff.py (D190). All SBOMs are invented."""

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

import sbom_diff as sd  # noqa: E402

TOOL = TOOLS / "sbom_diff.py"
ON = {**os.environ, "VILNA_SBOM_DIFF": "1"}
OFF = {k: v for k, v in os.environ.items() if k != "VILNA_SBOM_DIFF"}


def comp(
    name: str,
    version: object = "1.0",
    purl: str | None = None,
    licence: str | None = None,
    sha: str | None = None,
    **extra: object,
) -> dict[str, object]:
    c: dict[str, object] = {"type": "library", "name": name}
    if version is not None:
        c["version"] = version
    if purl:
        c["purl"] = purl
    if licence:
        c["licenses"] = [{"license": {"id": licence}}]
    if sha:
        c["hashes"] = [{"alg": "SHA-256", "content": sha}]
    c.update(extra)
    return c


def bom(components: list[object], spec: str = "1.6", **extra: object) -> dict[str, object]:
    d: dict[str, object] = {"bomFormat": "CycloneDX", "specVersion": spec, "components": components}
    d.update(extra)
    return d


class Base(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp(prefix="sbd190-"))

    def tearDown(self) -> None:
        shutil.rmtree(self.tmp, ignore_errors=True)

    def put(self, name: str, obj: object) -> str:
        p = self.tmp / name
        p.write_text(obj if isinstance(obj, str) else json.dumps(obj), encoding="utf-8")
        return str(p)

    def run_tool(self, *args: str, env: dict[str, str] | None = None):
        return subprocess.run(
            [sys.executable, str(TOOL), *args],
            capture_output=True,
            text=True,
            env=ON if env is None else env,
            timeout=120,
            check=False,
        )

    def diff(self, old: object, new: object, *opts: str):
        a = self.put("old.json", old)
        b = self.put("new.json", new)
        r = self.run_tool(a, b, "--json", *opts)
        return r, (json.loads(r.stdout) if r.stdout.strip() else None)


class Differences(Base):
    def test_same_is_exit_0(self) -> None:
        b = bom([comp("a", purl="pkg:pypi/a@1.0", sha="aa")])
        r, d = self.diff(b, b)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertFalse(d["changed"])

    def test_added_and_removed(self) -> None:
        r, d = self.diff(bom([comp("a"), comp("b")]), bom([comp("b"), comp("c")]))
        self.assertEqual(r.returncode, 1)
        self.assertEqual([e["name"] for e in d["added"]], ["c"])
        self.assertEqual([e["name"] for e in d["removed"]], ["a"])

    def test_version_change_by_purl(self) -> None:
        r, d = self.diff(
            bom([comp("a", "1.0", purl="pkg:pypi/a@1.0")]),
            bom([comp("a", "2.0", purl="pkg:pypi/a@2.0")]),
        )
        self.assertEqual(d["version_changes"], [{"name": "a", "old": ["1.0"], "new": ["2.0"]}])
        self.assertEqual(d["added"], [])

    def test_purl_qualifiers_ignored(self) -> None:
        self.assertEqual(
            sd.purl_without_version("pkg:rpm/opensuse/bash@5.2?arch=x86_64#sub"),
            "pkg:rpm/opensuse/bash",
        )
        self.assertEqual(sd.purl_without_version("pkg:rpm/opensuse/bash"), "pkg:rpm/opensuse/bash")

    def test_name_case_ignored_without_purl(self) -> None:
        r, d = self.diff(bom([comp("Alpha")]), bom([comp("alpha")]))
        self.assertEqual(r.returncode, 0)

    def test_group_separates_names(self) -> None:
        r, d = self.diff(bom([comp("x", group="one")]), bom([comp("x", group="two")]))
        self.assertEqual(len(d["added"]), 1)
        self.assertEqual(len(d["removed"]), 1)

    def test_licence_change_to_unknown(self) -> None:
        r, d = self.diff(bom([comp("a", licence="MIT")]), bom([comp("a", licence="Weird-1.0")]))
        ch = d["licence_changes"][0]
        self.assertEqual(ch["flags"], ["unknown"])
        self.assertEqual(ch["new_group"], "unknown")

    def test_licence_change_stronger(self) -> None:
        r, d = self.diff(bom([comp("a", licence="MIT")]), bom([comp("a", licence="GPL-3.0-only")]))
        self.assertEqual(d["licence_changes"][0]["flags"], ["stronger"])

    def test_licence_change_review(self) -> None:
        r, d = self.diff(bom([comp("a", licence="MIT")]), bom([comp("a", licence="SSPL-1.0")]))
        self.assertEqual(d["licence_changes"][0]["flags"], ["review"])

    def test_licence_removed(self) -> None:
        r, d = self.diff(bom([comp("a", licence="MIT")]), bom([comp("a")]))
        self.assertEqual(d["licence_changes"][0]["flags"], ["unknown"])

    def test_licence_expression_form(self) -> None:
        a = comp("a")
        a["licenses"] = [{"expression": "MIT OR Apache-2.0"}]
        b = comp("a")
        b["licenses"] = [{"license": {"id": "MIT"}}, {"license": {"id": "Apache-2.0"}}]
        r, d = self.diff(bom([a]), bom([b]))
        self.assertEqual(len(d["licence_changes"]), 1)

    def test_licence_groups(self) -> None:
        cases = {
            "MIT": "permissive",
            "GPL-2.0+": "strong",
            "GPL-2.0": "strong",
            "LGPL-2.1-or-later": "weak",
            "MIT OR GPL-3.0-only": "permissive",
            "MIT AND GPL-3.0-only": "strong",
            "GPL-2.0-only WITH Classpath-exception-2.0": "review",
            "LicenseRef-foo": "unknown",
            "(MIT OR BSD-3-Clause) AND SSPL-1.0": "review",
            "MIT OR": "unknown",
            "(MIT": "unknown",
            "": "unknown",
            None: "unknown",
        }
        for expr, want in cases.items():
            with self.subTest(expr=expr):
                self.assertEqual(sd.licence_group(expr), want)

    def test_same_version_other_hash(self) -> None:
        r, d = self.diff(bom([comp("a", "1.0", sha="aa")]), bom([comp("a", "1.0", sha="bb")]))
        self.assertEqual(r.returncode, 1)
        self.assertEqual(d["hash_changes"], [{"name": "a", "version": "1.0"}])

    def test_missing_purl_or_hash(self) -> None:
        r, d = self.diff(
            bom([]),
            bom(
                [
                    comp("a", purl="pkg:pypi/a@1", sha="aa"),
                    comp("b", purl="pkg:pypi/b@1"),
                    comp("c"),
                ]
            ),
        )
        miss = {e["name"]: e["missing"] for e in d["missing_purl_or_hash"]["new"]}
        self.assertEqual(miss, {"b": ["hash"], "c": ["purl", "hash"]})

    def test_two_versions_of_one_component(self) -> None:
        r, d = self.diff(
            bom([]),
            bom(
                [
                    comp("serde", "1.0", purl="pkg:cargo/serde@1.0"),
                    comp("serde", "2.0", purl="pkg:cargo/serde@2.0"),
                ]
            ),
        )
        multi = d["multiple_versions"]["new"]
        self.assertEqual(len(multi), 1)
        self.assertEqual(multi[0]["versions"], ["1.0", "2.0"])

    def test_nested_components(self) -> None:
        inner = comp("child")
        parent = comp("parent", components=[inner])
        r, d = self.diff(bom([parent]), bom([comp("parent")]))
        self.assertEqual([e["name"] for e in d["removed"]], ["child"])

    def test_metadata_component_counted(self) -> None:
        a = bom([], metadata={"component": comp("root", "1")})
        b = bom([], metadata={"component": comp("root", "2")})
        r, d = self.diff(a, b)
        self.assertEqual(len(d["version_changes"]), 1)

    def test_odd_versions(self) -> None:
        items = [
            comp("a", " 1.0"),
            comp("b", "1.0\u202e"),
            comp("c", "1.\u200b0"),
            comp("d", "1. 0"),
            comp("e", 5),
            comp("f", "1.0\x01"),
        ]
        r, d = self.diff(bom([]), bom(items))
        odd = {e["name"]: e["problem"] for e in d["odd_versions"]["new"]}
        self.assertEqual(set(odd), {"a", "b", "c", "d", "e", "f"})
        self.assertEqual(odd["e"], "not text")
        self.assertEqual(odd["a"], "leading or trailing space")

    def test_space_version_matches_clean_one(self) -> None:
        r, d = self.diff(bom([comp("a", "1.0")]), bom([comp("a", "1.0 ")]))
        self.assertEqual(d["version_changes"], [])
        self.assertEqual(len(d["odd_versions"]["new"]), 1)

    def test_component_without_name_skipped(self) -> None:
        r, d = self.diff(bom([]), bom([{"type": "library"}, comp("a")]))
        self.assertEqual(d["counts"]["new"], 1)


class Output(Base):
    def setUp(self) -> None:
        super().setUp()
        self.a = self.put("old.json", bom([comp("a", "1", licence="MIT")]))
        self.b = self.put("new.json", bom([comp("a", "2", licence="GPL-3.0-only"), comp("n")]))

    def test_markdown_default(self) -> None:
        r = self.run_tool(self.a, self.b)
        self.assertEqual(r.returncode, 1)
        self.assertIn("# SBOM difference", r.stdout)
        self.assertIn("## Version changes (1)", r.stdout)
        self.assertIn("stronger", r.stdout)

    def test_release_notes_en(self) -> None:
        r = self.run_tool(self.a, self.b, "--release-notes")
        self.assertTrue(r.stdout.startswith("## What changed in the components"))
        self.assertIn("Added (1): n", r.stdout)
        self.assertIn("the new licence is stricter", r.stdout)

    def test_release_notes_uk(self) -> None:
        r = self.run_tool(self.a, self.b, "--release-notes", "--lang", "uk")
        self.assertTrue(r.stdout.startswith("## Що змінилось у складі"))
        self.assertIn("Додано (1)", r.stdout)

    def test_release_notes_uk_no_version(self) -> None:
        old = self.put("nv-old.json", bom([]))
        new = self.put("nv-new.json", bom([comp("model", None)]))
        r = self.run_tool(old, new, "--release-notes", "--lang", "uk")
        self.assertIn("(без версії)", r.stdout)
        self.assertNotIn("(no version)", r.stdout)
        r = self.run_tool(old, new, "--release-notes")
        self.assertIn("(no version)", r.stdout)

    def test_release_notes_no_change(self) -> None:
        r = self.run_tool(self.a, self.a, "--release-notes")
        self.assertEqual(r.returncode, 0)
        self.assertIn("same as in the previous release", r.stdout)

    def test_notes_list_is_cut(self) -> None:
        many = self.put("many.json", bom([comp(f"p{i:03d}") for i in range(80)]))
        r = self.run_tool(self.a, many, "--release-notes")
        self.assertIn("(+30)", r.stdout)

    def test_output_escapes_markdown_and_hidden(self) -> None:
        evil = self.put("evil.json", bom([comp("a|b<c>", "1\u202e"), comp("[x](y)")]))
        r = self.run_tool(self.a, evil)
        self.assertNotIn("\u202e", r.stdout)
        self.assertIn("\\u202e", r.stdout)
        self.assertIn("a\\|b", r.stdout)
        self.assertNotIn("<c>", r.stdout)

    def test_json_output_ascii(self) -> None:
        uk = self.put("uk.json", bom([comp("мова")]))
        r = self.run_tool(self.a, uk, "--json")
        r.stdout.encode("ascii")
        self.assertEqual(json.loads(r.stdout)["format"], "vilna-sbom-diff/1")


class HostileInput(Base):
    def codes(self, content: object, name: str = "bad.json") -> int:
        good = self.put("good.json", bom([]))
        if isinstance(content, bytes):
            (self.tmp / name).write_bytes(content)
            bad = str(self.tmp / name)
        else:
            bad = self.put(name, content)
        return self.run_tool(good, bad).returncode

    def test_broken_json(self) -> None:
        self.assertEqual(self.codes('{"bomFormat": "CycloneDX", '), 2)

    def test_duplicate_keys(self) -> None:
        self.assertEqual(
            self.codes(
                '{"bomFormat": "CycloneDX", "specVersion": "1.6", '
                '"components": [], "components": []}'
            ),
            2,
        )

    def test_nan(self) -> None:
        self.assertEqual(self.codes('{"bomFormat": NaN}'), 2)

    def test_nul_and_utf8(self) -> None:
        self.assertEqual(self.codes(b'{"bomFormat": "CycloneDX"}\x00'), 2)
        self.assertEqual(self.codes(b"\xff\xfe{}"), 2)

    def test_bom_allowed(self) -> None:
        data = b"\xef\xbb\xbf" + json.dumps(bom([])).encode()
        self.assertEqual(self.codes(data), 0)

    def test_not_cyclonedx(self) -> None:
        self.assertEqual(self.codes({"spdxVersion": "SPDX-2.3"}), 2)
        self.assertEqual(self.codes([]), 2)

    def test_spec_version(self) -> None:
        self.assertEqual(self.codes(bom([], spec="1.3")), 2)
        self.assertEqual(self.codes(bom([], spec="1.7")), 0)

    def test_components_shape(self) -> None:
        self.assertEqual(self.codes(bom("x")), 2)  # type: ignore[arg-type]
        self.assertEqual(self.codes(bom(["x"])), 2)
        self.assertEqual(self.codes(bom([], metadata=[])), 2)
        self.assertEqual(self.codes(bom([comp("a", components="x")])), 2)

    def test_deep_nesting(self) -> None:
        deep = "[" * 100_000 + "]" * 100_000
        self.assertEqual(self.codes('{"a": ' + deep + "}"), 2)
        node: dict[str, object] = comp("leaf")
        for _ in range(80):
            node = comp("n", components=[node])
        self.assertEqual(self.codes(bom([node])), 2)

    def test_too_big(self) -> None:
        good = self.put("good.json", bom([]))
        big = self.tmp / "big.json"
        with big.open("wb") as fh:
            fh.truncate(sd.MAX_BYTES + 1)
        r = self.run_tool(good, str(big))
        self.assertEqual(r.returncode, 2)
        self.assertIn("larger than the limit", r.stderr)

    def test_missing_folder_symlink_fifo(self) -> None:
        good = self.put("good.json", bom([]))
        self.assertEqual(self.run_tool(good, str(self.tmp / "nope.json")).returncode, 2)
        self.assertEqual(self.run_tool(good, str(self.tmp)).returncode, 2)
        os.symlink(good, self.tmp / "link.json")
        self.assertEqual(self.run_tool(good, str(self.tmp / "link.json")).returncode, 2)
        os.mkfifo(self.tmp / "fifo.json")
        self.assertEqual(self.run_tool(good, str(self.tmp / "fifo.json")).returncode, 2)

    def test_long_strings(self) -> None:
        big = bom([comp("x" * 1_000_000, "1 " + "9" * 500_000, licence="(" * 100)])
        start = time.monotonic()
        self.assertEqual(self.codes(big), 1)
        self.assertLess(time.monotonic() - start, 30)

    def test_many_components(self) -> None:
        many = bom([comp(f"c{i}", purl=f"pkg:pypi/c{i}@1") for i in range(20_000)])
        start = time.monotonic()
        self.assertEqual(self.codes(many), 1)
        self.assertLess(time.monotonic() - start, 30)

    def test_random_documents(self) -> None:
        rnd = random.Random(190)
        values: list[object] = [None, 1, "x", [], {}, True, "\u202e", {"id": "MIT"}]
        for _ in range(40):
            items = []
            for _ in range(rnd.randint(0, 6)):
                items.append(
                    {
                        k: rnd.choice(values)
                        for k in rnd.sample(
                            [
                                "name",
                                "version",
                                "purl",
                                "licenses",
                                "hashes",
                                "components",
                                "group",
                            ],
                            rnd.randint(0, 5),
                        )
                    }
                )
            code = self.codes(bom(items))
            self.assertIn(code, (0, 1, 2))


class CommandLine(Base):
    def test_switched_off(self) -> None:
        a = self.put("a.json", bom([]))
        r = self.run_tool(a, a, env=OFF)
        self.assertEqual(r.returncode, 2)
        self.assertIn("switched off", r.stderr)
        self.assertEqual(self.run_tool("--help", env=OFF).returncode, 0)

    def test_wrong_calls(self) -> None:
        a = self.put("a.json", bom([]))
        self.assertEqual(self.run_tool(a).returncode, 2)
        self.assertEqual(self.run_tool(a, a, "--nope").returncode, 2)
        self.assertEqual(self.run_tool(a, a, "--lang", "es").returncode, 2)
        self.assertEqual(self.run_tool(a, a, "--json", "--release-notes").returncode, 2)

    def test_licence_tables_match_check_licence_mix(self) -> None:
        try:
            import check_licence_mix as clm
        except Exception:  # pragma: no cover - neighbour missing
            self.skipTest("check_licence_mix not importable")
        self.assertEqual(sd.PERMISSIVE, clm.PERMISSIVE)
        self.assertEqual(sd.WEAK, clm.WEAK)
        self.assertEqual(sd.STRONG, clm.STRONG)
        self.assertEqual(sd.RESTRICTED, clm.RESTRICTED)
        for lic in sorted(clm.PERMISSIVE | clm.WEAK | clm.STRONG | clm.RESTRICTED | {"foo"}):
            with self.subTest(lic=lic):
                self.assertEqual(sd.category(lic), clm.category(lic))

    def test_real_generators(self) -> None:
        root = TOOLS.parent
        if not (root / ".git").exists():
            self.skipTest("not a git checkout")
        env = {**os.environ, "SOURCE_DATE_EPOCH": "1700000000"}
        outs = []
        for tool, name in (("sbom_cdx.py", "a.json"), ("sbom_cyclonedx.py", "b.json")):
            out = str(self.tmp / name)
            r = subprocess.run(
                [sys.executable, str(TOOLS / tool), "--version", "0.1.0", "--out", out],
                cwd=root,
                capture_output=True,
                env=env,
                timeout=300,
                check=False,
            )
            if r.returncode != 0:
                self.skipTest(f"{tool} exit {r.returncode}")
            outs.append(out)
        r = self.run_tool(outs[0], outs[0], "--json")
        self.assertEqual(r.returncode, 0, r.stderr)
        r = self.run_tool(outs[1], outs[0], "--json")
        self.assertIn(r.returncode, (0, 1), r.stderr)


class Stricter(Base):
    """Cases added after the first mutation run."""

    def test_purl_qualifiers_without_version(self) -> None:
        self.assertEqual(
            sd.purl_without_version("pkg:rpm/opensuse/bash?arch=x86_64#sub"),
            "pkg:rpm/opensuse/bash",
        )
        r, _ = self.diff(
            bom([comp("bash", purl="pkg:rpm/opensuse/bash@5.2?arch=x86_64")]),
            bom([comp("bash", purl="pkg:rpm/opensuse/bash?arch=aarch64")]),
        )
        self.assertEqual(r.returncode, 0)

    def test_limit_is_checked_again_while_reading(self) -> None:
        from unittest import mock

        p = self.tmp / "grows.json"
        p.write_bytes(b"x" * 100)
        real = os.fstat

        def small(fd: int) -> os.stat_result:
            st = real(fd)
            fields = list(st)
            fields[6] = 1
            return os.stat_result(fields)

        with mock.patch.object(sd.os, "fstat", small), self.assertRaises(sd.InputError) as cm:
            sd.read_regular(str(p), limit=50)
        self.assertEqual(cm.exception.key, "too_big")
        with self.assertRaises(sd.InputError) as cm:
            sd.read_regular(str(p), limit=50)
        self.assertEqual(cm.exception.key, "too_big")
        self.assertEqual(sd.read_regular(str(p), limit=100), b"x" * 100)

    def test_nul_inside_a_string(self) -> None:
        good = self.put("good.json", bom([]))
        raw = (
            '{"bomFormat": "CycloneDX", "specVersion": "1.6", "components": [{"name": "a\u0000b"}]}'
        )
        p = self.tmp / "nul.json"
        p.write_bytes(raw.replace("\\u0000", "\x00").encode())
        self.assertIn(b"\x00", p.read_bytes())
        r = self.run_tool(good, str(p))
        self.assertEqual(r.returncode, 2)
        self.assertIn("NUL", r.stderr)

    def test_nan_in_a_value(self) -> None:
        good = self.put("good.json", bom([]))
        bad = self.tmp / "nan.json"
        bad.write_text(
            '{"bomFormat": "CycloneDX", "specVersion": "1.6", '
            '"components": [{"name": "a", "version": NaN}]}'
        )
        r = self.run_tool(good, str(bad))
        self.assertEqual(r.returncode, 2)
        self.assertIn("not valid JSON", r.stderr)

    def test_deep_properties_rejected(self) -> None:
        deep = '{"a": ' * 70 + "1" + "}" * 70
        doc = '{"bomFormat": "CycloneDX", "specVersion": "1.6", "components": [], "properties": '
        self.assertEqual(self.codes(doc + deep + "}"), 2)
        shallow = '{"a": ' * 20 + "1" + "}" * 20
        self.assertEqual(self.codes(doc + shallow + "}"), 0)
        too_deep = '{"a": ' * 63 + "1" + "}" * 63
        self.assertEqual(self.codes(doc + too_deep + "}"), 2)

    def codes(self, content: object, name: str = "bad.json") -> int:
        good = self.put("good.json", bom([]))
        if isinstance(content, bytes):
            (self.tmp / name).write_bytes(content)
            bad = str(self.tmp / name)
        else:
            bad = self.put(name, content)
        return self.run_tool(good, bad).returncode

    def test_other_bom_format_with_valid_spec(self) -> None:
        self.assertEqual(
            self.codes({"bomFormat": "SPDX", "specVersion": "1.6", "components": []}), 2
        )

    def test_nested_depth_counted_from_nested_lists(self) -> None:
        node: dict[str, object] = comp("leaf")
        for _ in range(28):
            node = comp("n", components=[node])
        self.assertEqual(self.codes(bom([node])), 1)
        for _ in range(8):
            node = comp("n", components=[node])
        self.assertEqual(self.codes(bom([node])), 2)

    def test_hash_case_and_space_ignored(self) -> None:
        r, d = self.diff(
            bom([comp("a", "1.0", sha="ABCDEF")]), bom([comp("a", "1.0", sha=" abcdef ")])
        )
        self.assertEqual(r.returncode, 0)
        self.assertEqual(d["hash_changes"], [])

    def test_licence_name_form(self) -> None:
        a = comp("a")
        a["licenses"] = [{"license": {"name": "Weird-1.0"}}]
        r, d = self.diff(bom([comp("a", licence="MIT")]), bom([a]))
        self.assertEqual(d["licence_changes"][0]["new"], ["Weird-1.0"])

    def test_expression_form_value_is_kept(self) -> None:
        a = comp("a")
        a["licenses"] = [{"expression": "MIT OR Apache-2.0"}]
        r, d = self.diff(bom([comp("a", licence="MIT")]), bom([a]))
        self.assertEqual(len(d["licence_changes"]), 1)
        r, d = self.diff(bom([a]), bom([a]))
        self.assertEqual(r.returncode, 0)
        b = comp("a")
        b["licenses"] = [{"license": {"id": "MIT OR Apache-2.0"}}]
        r, d = self.diff(bom([a]), bom([b]))
        self.assertEqual(r.returncode, 0)

    def test_non_regular_files_are_named(self) -> None:
        good = self.put("good.json", bom([]))
        os.mkfifo(self.tmp / "fifo2.json")
        for path in (str(self.tmp), str(self.tmp / "fifo2.json")):
            r = self.run_tool(good, path)
            self.assertEqual(r.returncode, 2)
            self.assertIn("not a regular file", r.stderr)

    def test_trailing_tokens_and_plus(self) -> None:
        self.assertEqual(sd.licence_group("MIT GPL-3.0-only"), "unknown")
        self.assertEqual(sd.licence_group("(MIT))"), "unknown")
        self.assertEqual(sd.normalise_id("GPL-2.0+"), "gpl-2.0-or-later")
        self.assertEqual(sd.normalise_id("LGPL-2.1+"), "lgpl-2.1-or-later")
        self.assertEqual(sd.normalise_id("GPL-2.0"), "gpl-2.0-only")

    def test_hash_change_only_with_same_version(self) -> None:
        r, d = self.diff(bom([comp("a", "1.0", sha="aa")]), bom([comp("a", "2.0", sha="bb")]))
        self.assertEqual(d["hash_changes"], [])
        self.assertEqual(len(d["version_changes"]), 1)

    def test_licence_change_alone_is_exit_1(self) -> None:
        r, d = self.diff(bom([comp("a", licence="MIT")]), bom([comp("a", licence="BSD-3-Clause")]))
        self.assertEqual(r.returncode, 1)
        self.assertEqual(len(d["licence_changes"]), 1)

    def test_translation_with_wrong_placeholders_is_ignored(self) -> None:
        class Wrong:
            def gettext(self, text: str) -> str:
                return "broken {other}" if "{" in text else text

        tr = sd.Translator.__new__(sd.Translator)
        tr._t = Wrong()
        self.assertEqual(tr("{path}: missing"), "{path}: missing")
        self.assertEqual(tr("plain"), "plain")


if __name__ == "__main__":
    unittest.main()
