#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Tests for tools/bookmarks_import.py (D283). Invented profiles in temporary folders only."""

from __future__ import annotations

import contextlib
import io
import json
import os
import stat
import subprocess
import sys
import tempfile
import unittest
from html.parser import HTMLParser
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.dont_write_bytecode = True

import bookmarks_import as bi  # noqa: E402

TOOL = HERE / "bookmarks_import.py"

# 2024-01-18T00:00:00Z in Chromium time (microseconds since 1601-01-01 UTC).
T_2024 = "13350009600000000"
T_2024_UNIX = 1705536000
RLO = "\u202e"
ZWSP = "\u200b"
LSEP = "\u2028"


def link(name: object, url: object, added: object = T_2024) -> dict:
    node = {"name": name, "type": "url", "url": url}
    if added is not None:
        node["date_added"] = added
    return node


def folder(name: object, children: object, **extra: object) -> dict:
    node = {"name": name, "type": "folder", "children": children, "date_modified": "0"}
    node.update(extra)
    return node


def chrome_fixture() -> dict:
    return {
        "checksum": "0000",
        "roots": {
            "bookmark_bar": folder(
                "Bookmarks bar",
                [
                    link("Вікіпедія", "https://uk.wikipedia.org/"),
                    folder(
                        "Робота",
                        [
                            link("Пошта", "https://mail.example.com/"),
                            folder("Глибше", [link("Глибоко", "https://deep.example.com/")]),
                        ],
                    ),
                ],
                date_added=T_2024,
            ),
            "other": folder("Other bookmarks", [link("Noticias", "https://noticias.example.es/")]),
            "synced": folder("Mobile bookmarks", [link("Móvil 📱", "http://movil.example.es/")]),
        },
        "version": 1,
    }


def edge_fixture() -> dict:
    data = chrome_fixture()
    data["roots"]["bookmark_bar"]["children"].append(
        link("El País", "https://elpais.example.es/?a=1&b=2")
    )
    data["roots"]["synced"]["name"] = "Mobile favorites"
    return data


class Collector(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.links: list[tuple[dict, str]] = []
        self.folders: list[tuple[dict, str]] = []
        self.tags: list[str] = []
        self._stack: list[list] = []

    def handle_starttag(self, tag: str, attrs: list) -> None:
        self.tags.append(tag)
        if tag in ("a", "h3"):
            self._stack.append([tag, dict(attrs), ""])

    def handle_data(self, data: str) -> None:
        if self._stack:
            self._stack[-1][2] += data

    def handle_endtag(self, tag: str) -> None:
        if tag in ("a", "h3") and self._stack and self._stack[-1][0] == tag:
            _, attrs, text = self._stack.pop()
            (self.links if tag == "a" else self.folders).append((attrs, text))


def parse(html_text: str) -> Collector:
    collector = Collector()
    collector.feed(html_text)
    collector.close()
    return collector


class Base(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)
        self.addCleanup(self._tmp.cleanup)

    def write(self, name: str, data: object, folder_path: Path | None = None) -> Path:
        target = (folder_path or self.tmp) / name
        if isinstance(data, bytes):
            target.write_bytes(data)
        elif isinstance(data, str):
            target.write_text(data, encoding="utf-8")
        else:
            target.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
        return target

    def run_tool(self, *args: str, env: dict | None = None) -> tuple[int, str, str]:
        out, err = io.StringIO(), io.StringIO()
        full_env = {} if env is None else env
        with (
            mock.patch.dict(os.environ, full_env, clear=True),
            contextlib.redirect_stdout(out),
            contextlib.redirect_stderr(err),
        ):
            code = bi.main(list(args))
        return code, out.getvalue(), err.getvalue()

    def convert(self, data: object, *args: str) -> tuple[int, str, str]:
        path = self.write("Bookmarks", data)
        return self.run_tool("--enable", *args, str(path))


class FlagAndUsage(Base):
    def test_off_by_default(self) -> None:
        path = self.write("Bookmarks", chrome_fixture())
        code, out, err = self.run_tool(str(path))
        self.assertEqual(code, 2)
        self.assertEqual(out, "")
        self.assertIn("off", err)

    def test_env_flag_values(self) -> None:
        path = self.write("Bookmarks", chrome_fixture())
        for value in ("0", "", "off", "no", "false"):
            code, _, _ = self.run_tool(str(path), env={"VILNA_BOOKMARKS_IMPORT": value})
            self.assertEqual(code, 2, value)
        for value in ("1", "true", "yes", "on"):
            code, out, _ = self.run_tool(str(path), env={"VILNA_BOOKMARKS_IMPORT": value})
            self.assertEqual(code, 0, value)
            self.assertTrue(out.startswith("<!DOCTYPE NETSCAPE-Bookmark-file-1>"))

    def test_help_works_when_off(self) -> None:
        code, out, _ = self.run_tool("--help")
        self.assertEqual(code, 0)
        self.assertIn("--output", out)

    def test_usage_errors(self) -> None:
        for args in (
            [],
            ["--enable"],
            ["--enable", "--nope", "x"],
            ["--enable", "--max-bytes", "0", "x"],
        ):
            code, _, _ = self.run_tool(*args)
            self.assertEqual(code, 2, args)

    def test_missing_path(self) -> None:
        code, _, err = self.run_tool("--enable", str(self.tmp / "missing"))
        self.assertEqual(code, 2)
        self.assertIn("cannot read", err)

    def test_cli_subprocess(self) -> None:
        path = self.write("Bookmarks", chrome_fixture())
        proc = subprocess.run(
            [sys.executable, str(TOOL), "--enable", str(path)],
            capture_output=True,
            text=True,
            timeout=60,
            env={"PATH": os.environ.get("PATH", "")},
            check=False,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn("PERSONAL_TOOLBAR_FOLDER", proc.stdout)


class Conversion(Base):
    def test_chrome_roots_and_nesting(self) -> None:
        code, out, _ = self.convert(chrome_fixture())
        self.assertEqual(code, 0)
        self.assertTrue(out.startswith("<!DOCTYPE NETSCAPE-Bookmark-file-1>\n"))
        doc = parse(out)
        titles = [text for _, text in doc.folders]
        self.assertEqual(
            titles, ["Bookmarks bar", "Робота", "Глибше", "Other bookmarks", "Mobile bookmarks"]
        )
        attrs = {text: a for a, text in doc.folders}
        self.assertEqual(attrs["Bookmarks bar"].get("personal_toolbar_folder"), "true")
        self.assertEqual(attrs["Other bookmarks"].get("unfiled_bookmarks_folder"), "true")
        self.assertNotIn("personal_toolbar_folder", attrs["Mobile bookmarks"])
        self.assertEqual(attrs["Bookmarks bar"].get("add_date"), str(T_2024_UNIX))
        hrefs = [a["href"] for a, _ in doc.links]
        self.assertEqual(
            hrefs,
            [
                "https://uk.wikipedia.org/",
                "https://mail.example.com/",
                "https://deep.example.com/",
                "https://noticias.example.es/",
                "http://movil.example.es/",
            ],
        )
        self.assertIn("Móvil 📱", [t for _, t in doc.links])
        # Nesting: the deep link is indented more than the folder "Робота".
        deep = next(line for line in out.splitlines() if "deep.example.com" in line)
        top = next(line for line in out.splitlines() if "uk.wikipedia" in line)
        self.assertGreater(len(deep) - len(deep.lstrip()), len(top) - len(top.lstrip()))

    def test_edge_fixture(self) -> None:
        code, out, _ = self.convert(edge_fixture())
        self.assertEqual(code, 0)
        doc = parse(out)
        self.assertIn("https://elpais.example.es/?a=1&b=2", [a["href"] for a, _ in doc.links])
        self.assertIn("&amp;b=2", out)
        self.assertIn("Mobile favorites", [t for _, t in doc.folders])

    def test_root_order_is_bar_other_synced(self) -> None:
        data = chrome_fixture()
        roots = data["roots"]
        data["roots"] = {
            "synced": roots["synced"],
            "other": roots["other"],
            "bookmark_bar": roots["bookmark_bar"],
        }
        _, out, _ = self.convert(data)
        titles = [t for _, t in parse(out).folders]
        self.assertEqual(titles[0], "Bookmarks bar")
        self.assertLess(titles.index("Other bookmarks"), titles.index("Mobile bookmarks"))

    def test_missing_roots_are_fine(self) -> None:
        data = {
            "roots": {"bookmark_bar": folder("Bookmarks bar", [link("A", "https://a.example/")])}
        }
        code, out, _ = self.convert(data)
        self.assertEqual(code, 0)
        self.assertEqual([t for _, t in parse(out).folders], ["Bookmarks bar"])

    def test_root_without_name_gets_default(self) -> None:
        data = {"roots": {"bookmark_bar": {"type": "folder", "children": []}}}
        code, out, _ = self.convert(data)
        self.assertEqual(code, 0)
        self.assertIn(">Bookmarks bar</H3>", out)

    def test_extra_root_folder_kept(self) -> None:
        data = chrome_fixture()
        data["roots"]["workspaces"] = folder("Workspaces", [link("W", "https://w.example/")])
        code, out, _ = self.convert(data)
        self.assertEqual(code, 0)
        self.assertIn("https://w.example/", out)

    def test_unicode_titles_preserved(self) -> None:
        data = {
            "roots": {"other": folder("Інше", [link("España ñ 日本 😀", "https://x.example/")])}
        }
        _, out, _ = self.convert(data)
        self.assertIn("España ñ 日本 😀", out)
        self.assertIn("Інше", out)

    def test_empty_title_falls_back_to_url(self) -> None:
        data = {"roots": {"other": folder("O", [link("", "https://x.example/p")])}}
        _, out, _ = self.convert(data)
        self.assertIn(">https://x.example/p</A>", out)

    def test_node_without_type_inferred(self) -> None:
        data = {"roots": {"other": {"children": [{"name": "A", "url": "https://a.example/"}]}}}
        code, out, _ = self.convert(data)
        self.assertEqual(code, 0)
        self.assertIn('HREF="https://a.example/"', out)


class Timestamps(Base):
    def test_conversion(self) -> None:
        self.assertEqual(bi.webkit_to_unix(T_2024), T_2024_UNIX)
        self.assertEqual(bi.webkit_to_unix(11644473600_000_000 + 5_000_000), 5)
        self.assertEqual(bi.webkit_to_unix(str(11644473600_000_000 + 5_999_999)), 5)

    def test_invalid_values(self) -> None:
        for value in ("0", 0, "-5", -5, "abc", "", True, None, 1.5, [], "9" * 21, "١٢", " 12x"):
            self.assertIsNone(bi.webkit_to_unix(value), repr(value))

    def test_before_1970_and_absurd_future(self) -> None:
        self.assertIsNone(bi.webkit_to_unix("10000000000000000"))  # before 1970
        self.assertIsNone(bi.webkit_to_unix(str(10**18)))
        self.assertIsNone(bi.webkit_to_unix(str(2**63 - 1)))

    def test_huge_timestamp_omitted_in_output(self) -> None:
        data = {"roots": {"other": folder("O", [link("A", "https://a.example/", "9" * 19)])}}
        code, out, err = self.convert(data, "--json-report", "-")
        self.assertEqual(code, 0)
        self.assertNotIn("ADD_DATE", out.split("<DL><p>", 1)[1].split("Other")[0] + out)
        self.assertEqual(json.loads(err)["omitted_dates"], 1)

    def test_date_modified_zero_not_an_issue(self) -> None:
        code, _, err = self.convert(chrome_fixture(), "--strict", "--json-report", "-")
        self.assertEqual(code, 0)
        self.assertEqual(json.loads(err)["omitted_dates"], 0)

    def test_bad_date_added_is_issue_under_strict(self) -> None:
        data = {"roots": {"other": folder("O", [link("A", "https://a.example/", "yesterday")])}}
        code, out, _ = self.convert(data, "--strict")
        self.assertEqual(code, 1)
        self.assertIn('HREF="https://a.example/"', out)
        code, _, _ = self.convert(data)
        self.assertEqual(code, 0)


class Schemes(Base):
    UNSAFE = [
        "javascript:alert(1)",
        "JAVASCRIPT:alert(1)",
        "  javascript:alert(1)",
        "java\tscript:alert(1)",
        "java\nscript:alert(1)",
        "\x01javascript:alert(1)",
        "data:text/html,<script>alert(1)</script>",
        "vbscript:msgbox(1)",
        "file:///etc/passwd",
        "blob:https://example.com/uuid",
        "chrome://settings",
        "edge://settings",
        "about:blank",
        "chrome-extension://abcdef/page.html",
        "ftp://ftp.example.com/file",
        "mailto:someone@example.com",
        "place:sort=8",
        "//example.com/protocol-relative",
        "example.com/relative",
    ]

    def test_unsafe_schemes_skipped(self) -> None:
        for url in self.UNSAFE:
            data = {
                "roots": {"other": folder("O", [link("X", url), link("OK", "https://ok.example/")])}
            }
            code, out, err = self.convert(data, "--json-report", "-")
            self.assertEqual(code, 0, url)
            doc = parse(out)
            self.assertEqual([a["href"] for a, _ in doc.links], ["https://ok.example/"], url)
            self.assertEqual(json.loads(err)["skipped_unsafe_urls"], 1, url)
            self.assertNotIn("alert", out)

    def test_unsafe_gives_1_under_strict(self) -> None:
        data = {"roots": {"other": folder("O", [link("X", "javascript:alert(1)")])}}
        code, out, _ = self.convert(data, "--strict")
        self.assertEqual(code, 1)
        self.assertTrue(out.startswith("<!DOCTYPE"))

    def test_ftp_with_flag(self) -> None:
        data = {"roots": {"other": folder("O", [link("F", "ftp://ftp.example.com/file")])}}
        code, out, _ = self.convert(data, "--allow-ftp", "--strict")
        self.assertEqual(code, 0)
        self.assertIn('HREF="ftp://ftp.example.com/file"', out)

    def test_http_without_host_invalid(self) -> None:
        for url in ("https://", "http:///path", "https://[bad"):
            data = {"roots": {"other": folder("O", [link("X", url)])}}
            code, out, err = self.convert(data, "--json-report", "-")
            self.assertEqual(code, 0, url)
            self.assertEqual(parse(out).links, [], url)
            self.assertEqual(json.loads(err)["skipped_invalid_urls"], 1, url)

    def test_too_long_url_skipped(self) -> None:
        url = "https://example.com/" + "a" * bi.MAX_URL_CHARS
        data = {"roots": {"other": folder("O", [link("X", url)])}}
        _, out, err = self.convert(data, "--json-report", "-")
        self.assertEqual(parse(out).links, [])
        self.assertEqual(json.loads(err)["skipped_invalid_urls"], 1)

    def test_urls_not_printed_in_report(self) -> None:
        data = {"roots": {"other": folder("O", [link("X", "javascript:secretmarker")])}}
        _, _, err = self.convert(data, "--summary", "--json-report", "-")
        self.assertNotIn("secretmarker", err)
        self.assertIn("javascript (1)", err)


class Escaping(Base):
    def test_title_injection_escaped(self) -> None:
        evil = '"><script>alert(1)</script>'
        data = {
            "roots": {
                "other": folder("</H3><script>x</script>", [link(evil, "https://a.example/")])
            }
        }
        code, out, _ = self.convert(data)
        self.assertEqual(code, 0)
        self.assertNotIn("<script>", out)
        doc = parse(out)
        self.assertEqual(doc.links[0][1], evil)
        self.assertIn("</H3><script>x</script>", [t for _, t in doc.folders])
        self.assertNotIn("script", doc.tags)

    def test_title_closing_anchor(self) -> None:
        evil = '</A><A HREF="javascript:alert(1)">x'
        data = {"roots": {"other": folder("O", [link(evil, "https://a.example/")])}}
        _, out, _ = self.convert(data)
        doc = parse(out)
        self.assertEqual(len(doc.links), 1)
        self.assertEqual(doc.links[0][0]["href"], "https://a.example/")
        self.assertEqual(doc.links[0][1], evil)

    def test_url_attribute_breakout(self) -> None:
        url = 'https://a.example/" onclick="alert(1)" x="'
        data = {"roots": {"other": folder("O", [link("A", url)])}}
        _, out, _ = self.convert(data)
        doc = parse(out)
        self.assertEqual(len(doc.links), 1)
        # Spaces are removed from URLs, as browsers do; the quotes are still escaped.
        self.assertEqual(doc.links[0][0]["href"], url.replace(" ", ""))
        self.assertNotIn('" onclick', out)
        self.assertNotIn("onclick", doc.links[0][0])
        self.assertIn("&quot;", out)

    def test_ampersand_and_quotes(self) -> None:
        data = {
            "roots": {
                "other": folder(
                    "A & B", [link("Tom & 'Jerry' \"q\"", "https://a.example/?x=1&y=2")]
                )
            }
        }
        _, out, _ = self.convert(data)
        doc = parse(out)
        self.assertEqual(doc.links[0][1], "Tom & 'Jerry' \"q\"")
        self.assertEqual(doc.links[0][0]["href"], "https://a.example/?x=1&y=2")
        self.assertIn("A &amp; B", out)

    def test_control_and_bidi_removed(self) -> None:
        title = "abc" + RLO + "gpj.exe\x00\x07" + ZWSP + LSEP + "end"
        data = {"roots": {"other": folder("F" + RLO, [link(title, "https://a.example/")])}}
        code, out, err = self.convert(data, "--json-report", "-")
        self.assertEqual(code, 0)
        for ch in (RLO, ZWSP, LSEP, "\x00", "\x07"):
            self.assertNotIn(ch, out)
        self.assertEqual(parse(out).links[0][1], "abcgpj.exeend")
        self.assertEqual(json.loads(err)["cleaned_titles"], 2)

    def test_long_title_shortened(self) -> None:
        data = {"roots": {"other": folder("O", [link("я" * 5000, "https://a.example/")])}}
        code, out, err = self.convert(data, "--strict", "--json-report", "-")
        self.assertEqual(code, 1)
        self.assertEqual(len(parse(out).links[0][1]), bi.MAX_TITLE_CHARS)
        self.assertEqual(json.loads(err)["shortened_titles"], 1)

    def test_whitespace_in_title_collapsed_not_issue(self) -> None:
        data = {"roots": {"other": folder("O", [link("  a   b  ", "https://a.example/")])}}
        code, out, _ = self.convert(data, "--strict")
        self.assertEqual(code, 0)
        self.assertEqual(parse(out).links[0][1], "a b")


class MalformedNodes(Base):
    def report(self, data: object) -> tuple[int, str, dict]:
        code, out, err = self.convert(data, "--json-report", "-")
        return code, out, json.loads(err)

    def test_children_not_list(self) -> None:
        data = {"roots": {"other": {"name": "O", "type": "folder", "children": {"a": 1}}}}
        code, _, rep = self.report(data)
        self.assertEqual(code, 0)
        self.assertEqual(rep["skipped_malformed_nodes"], 1)

    def test_child_not_object(self) -> None:
        data = {"roots": {"other": folder("O", ["str", 5, None, []])}}
        _, _, rep = self.report(data)
        self.assertEqual(rep["skipped_malformed_nodes"], 4)

    def test_missing_url(self) -> None:
        data = {"roots": {"other": folder("O", [{"name": "X", "type": "url"}])}}
        _, out, rep = self.report(data)
        self.assertEqual(rep["skipped_malformed_nodes"], 1)
        self.assertEqual(parse(out).links, [])

    def test_url_wrong_type(self) -> None:
        data = {"roots": {"other": folder("O", [link("X", 42), link("Y", None)])}}
        _, _, rep = self.report(data)
        self.assertEqual(rep["skipped_malformed_nodes"], 2)

    def test_name_wrong_type(self) -> None:
        data = {"roots": {"other": folder("O", [link(["x"], "https://a.example/")])}}
        _, out, rep = self.report(data)
        self.assertEqual(rep["skipped_malformed_nodes"], 1)
        self.assertEqual(parse(out).links[0][1], "https://a.example/")

    def test_unknown_type(self) -> None:
        data = {"roots": {"other": folder("O", [{"name": "X", "type": "separator"}])}}
        _, _, rep = self.report(data)
        self.assertEqual(rep["skipped_malformed_nodes"], 1)

    def test_root_not_object(self) -> None:
        data = chrome_fixture()
        data["roots"]["other"] = "broken"
        code, out, rep = self.report(data)
        self.assertEqual(code, 0)
        self.assertEqual(rep["skipped_malformed_nodes"], 1)
        self.assertIn("uk.wikipedia.org", out)

    def test_malformed_strict_exit_1(self) -> None:
        data = {"roots": {"other": folder("O", ["str"])}}
        code, _, _ = self.convert(data, "--strict")
        self.assertEqual(code, 1)


class HostileFiles(Base):
    def test_roots_not_dict(self) -> None:
        for roots in ([], "x", 5, None):
            code, out, err = self.convert({"roots": roots})
            self.assertEqual(code, 2, roots)
            self.assertEqual(out, "")
            self.assertIn("roots", err)

    def test_roots_missing_or_top_level_list(self) -> None:
        for data in ({"version": 1}, [], "text", 3):
            code, _, _ = self.convert(data)
            self.assertEqual(code, 2, data)

    def test_bad_json(self) -> None:
        for text in ("{", "", '{"roots": ', "not json"):
            code, out, _ = self.convert(text)
            self.assertEqual(code, 2, text)
            self.assertEqual(out, "")

    def test_duplicate_keys(self) -> None:
        text = '{"roots": {"other": {"type": "folder", "children": []}}, "roots": {}}'
        code, _, err = self.convert(text)
        self.assertEqual(code, 2)
        self.assertIn("duplicate", err)
        text = '{"roots": {"other": {"type": "folder", "type": "url", "children": []}}}'
        code, _, _ = self.convert(text)
        self.assertEqual(code, 2)

    def test_nan_infinity(self) -> None:
        for value in ("NaN", "Infinity", "-Infinity"):
            text = '{"roots": {"other": {"type": "folder", "children": [], "x": ' + value + "}}}"
            code, _, err = self.convert(text)
            self.assertEqual(code, 2, value)
            self.assertIn(value, err)

    def test_invalid_utf8(self) -> None:
        code, _, err = self.convert(b'{"roots": {"other": {"name": "\xff\xfe"}}}')
        self.assertEqual(code, 2)
        self.assertIn("UTF-8", err)

    def test_nul_byte(self) -> None:
        code, _, _ = self.convert(b'{"roots": {}}\x00')
        self.assertEqual(code, 2)

    def test_utf8_bom_accepted(self) -> None:
        raw = b"\xef\xbb\xbf" + json.dumps(chrome_fixture()).encode("utf-8")
        code, _, _ = self.convert(raw)
        self.assertEqual(code, 0)

    def test_deep_json_nesting(self) -> None:
        text = '{"roots": {"other": {"type": "folder", "x": ' + "[" * 200 + "]" * 200 + "}}}"
        code, _, err = self.convert(text)
        self.assertEqual(code, 2)
        self.assertIn("nested", err)

    def test_brackets_inside_strings_do_not_count(self) -> None:
        self.assertEqual(bi.json_depth('{"a": "[[[[[[[[[[", "b": "\\""}'), 1)
        self.assertEqual(bi.json_depth("[[[]]]"), 3)

    def test_deep_folders(self) -> None:
        node: dict = link("leaf", "https://leaf.example/")
        for _ in range(40):
            node = folder("f", [node])
        code, _, err = self.convert({"roots": {"other": node}})
        self.assertEqual(code, 2)
        self.assertTrue("folders" in err or "nested" in err, err)

    def test_folder_depth_limit_on_parsed_tree(self) -> None:
        node: dict = link("leaf", "https://leaf.example/")
        for _ in range(40):
            node = folder("f", [node])
        with self.assertRaises(bi.InputError) as ctx:
            bi.Converter().convert({"roots": {"other": node}})
        self.assertIn("folders", str(ctx.exception))

    def test_folder_depth_within_limit(self) -> None:
        node: dict = link("leaf", "https://leaf.example/")
        for _ in range(25):
            node = folder("f", [node])
        code, out, _ = self.convert({"roots": {"other": node}})
        self.assertEqual(code, 0)
        self.assertIn("leaf.example", out)

    def test_too_many_nodes(self) -> None:
        data = {"roots": {"other": folder("O", [link("a", "https://a.example/")] * 20)}}
        with mock.patch.object(bi, "MAX_NODES", 10):
            code, _, err = self.convert(data)
        self.assertEqual(code, 2)
        self.assertIn("more than", err)

    def test_oversized(self) -> None:
        path = self.write("Bookmarks", chrome_fixture())
        code, _, err = self.run_tool("--enable", "--max-bytes", "10", str(path))
        self.assertEqual(code, 2)
        self.assertIn("larger", err)
        big = self.tmp / "big"
        big.write_bytes(b" " * (bi.DEFAULT_MAX_BYTES + 1))
        code, _, _ = self.run_tool("--enable", str(big))
        self.assertEqual(code, 2)

    def test_symlink_input(self) -> None:
        real = self.write("Bookmarks", chrome_fixture())
        sym = self.tmp / "link"
        sym.symlink_to(real)
        code, _, err = self.run_tool("--enable", str(sym))
        self.assertEqual(code, 2)
        self.assertIn("symbolic link", err)

    def test_symlink_profile_directory(self) -> None:
        prof = self.tmp / "Default"
        prof.mkdir()
        self.write("Bookmarks", chrome_fixture(), prof)
        sym = self.tmp / "ProfileLink"
        sym.symlink_to(prof)
        code, _, _ = self.run_tool("--enable", str(sym))
        self.assertEqual(code, 2)

    def test_symlink_bookmarks_in_profile(self) -> None:
        real = self.write("real.json", chrome_fixture())
        prof = self.tmp / "Default"
        prof.mkdir()
        (prof / "Bookmarks").symlink_to(real)
        code, _, err = self.run_tool("--enable", str(prof))
        self.assertEqual(code, 2)
        self.assertIn("symbolic link", err)

    def test_fifo_input_does_not_block(self) -> None:
        fifo = self.tmp / "Bookmarks"
        os.mkfifo(fifo)
        proc = subprocess.run(
            [sys.executable, str(TOOL), "--enable", str(fifo)],
            capture_output=True,
            text=True,
            timeout=20,
            check=False,
        )
        self.assertEqual(proc.returncode, 2)
        self.assertIn("not a regular file", proc.stderr)

    def test_fifo_bookmarks_in_profile_does_not_block(self) -> None:
        prof = self.tmp / "Default"
        prof.mkdir()
        os.mkfifo(prof / "Bookmarks")
        proc = subprocess.run(
            [sys.executable, str(TOOL), "--enable", str(prof)],
            capture_output=True,
            text=True,
            timeout=20,
            check=False,
        )
        self.assertEqual(proc.returncode, 2)

    def test_directory_named_bookmarks(self) -> None:
        prof = self.tmp / "Default"
        (prof / "Bookmarks").mkdir(parents=True)
        code, _, err = self.run_tool("--enable", str(prof))
        self.assertEqual(code, 2)
        self.assertIn("directory", err)

    def test_socket_input(self) -> None:
        import socket

        sock_path = self.tmp / "sock"
        server = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.addCleanup(server.close)
        server.bind(str(sock_path))
        code, _, _ = self.run_tool("--enable", str(sock_path))
        self.assertEqual(code, 2)

    def test_device_input(self) -> None:
        code, _, _ = self.run_tool("--enable", "/dev/null")
        self.assertEqual(code, 2)


class ProfileDirectory(Base):
    PRIVATE = ["Login Data", "Cookies", "Web Data", "History", "Local State", "Preferences"]

    def make_profile(self, trap: str) -> Path:
        prof = self.tmp / "Default"
        prof.mkdir()
        self.write("Bookmarks", chrome_fixture(), prof)
        (prof / "Network").mkdir()
        for name in self.PRIVATE:
            (prof / name).write_bytes(b"SQLite format 3\x00 invented")
        (prof / "Network" / "Cookies").write_bytes(b"invented")
        if trap == "chmod":
            for name in self.PRIVATE:
                os.chmod(prof / name, 0)
            os.chmod(prof / "Network" / "Cookies", 0)
        elif trap == "fifo":
            for name in self.PRIVATE:
                (prof / name).unlink()
                os.mkfifo(prof / name)
            (prof / "Network" / "Cookies").unlink()
            os.mkfifo(prof / "Network" / "Cookies")
        self.addCleanup(self._restore, prof)
        return prof

    def _restore(self, prof: Path) -> None:
        for name in self.PRIVATE:
            path = prof / name
            if path.exists() and not stat.S_ISFIFO(os.lstat(path).st_mode):
                os.chmod(path, 0o600)

    def check_untouched(self, prof: Path, trap: str) -> None:
        seen: list[str] = []

        def spy(real):
            def wrapper(path, *args, **kwargs):
                with contextlib.suppress(TypeError):
                    seen.append(os.fsdecode(path))
                return real(path, *args, **kwargs)

            return wrapper

        def no_listing(*args, **kwargs):
            raise AssertionError("the profile directory must not be listed")

        patches = [
            mock.patch.object(os, name, spy(getattr(os, name)))
            for name in ("open", "stat", "lstat")
        ]
        patches += [
            mock.patch.object(os, "listdir", no_listing),
            mock.patch.object(os, "scandir", no_listing),
        ]
        patches.append(mock.patch("builtins.open", spy(open)))
        with contextlib.ExitStack() as stack:
            for patch in patches:
                stack.enter_context(patch)
            code, out, err = self.run_tool("--enable", "--summary", str(prof))
        self.assertEqual(code, 0, err)
        self.assertIn("uk.wikipedia.org", out)
        self.assertTrue(seen)
        allowed = {str(prof), str(prof / "Bookmarks")}
        for path in seen:
            self.assertIn(os.path.normpath(path) if os.path.isabs(path) else path, allowed, seen)
        for name in [*self.PRIVATE, "Network"]:
            self.assertFalse(any(name in p for p in seen), (name, seen))

    def test_profile_with_unreadable_private_files(self) -> None:
        prof = self.make_profile("chmod")
        self.check_untouched(prof, "chmod")

    def test_profile_with_fifo_traps(self) -> None:
        prof = self.make_profile("fifo")
        self.check_untouched(prof, "fifo")

    def test_profile_subprocess_with_fifo_traps(self) -> None:
        prof = self.make_profile("fifo")
        proc = subprocess.run(
            [sys.executable, str(TOOL), "--enable", str(prof)],
            capture_output=True,
            text=True,
            timeout=20,
            check=False,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn("Mobile bookmarks", proc.stdout)

    def test_profile_without_bookmarks(self) -> None:
        prof = self.tmp / "Empty"
        prof.mkdir()
        (prof / "Login Data").write_bytes(b"x")
        code, _, err = self.run_tool("--enable", str(prof))
        self.assertEqual(code, 2)
        self.assertIn("Bookmarks", err)

    def test_private_file_named_directly_refused(self) -> None:
        for name in ("Login Data", "Cookies", "History", "Local State", "Preferences", "Web Data"):
            path = self.write(name, chrome_fixture())
            code, out, err = self.run_tool("--enable", str(path))
            self.assertEqual(code, 2, name)
            self.assertEqual(out, "")
            self.assertIn("private", err)

    def test_bookmarks_copy_with_other_name_allowed(self) -> None:
        path = self.write("Bookmarks.backup-copy", chrome_fixture())
        code, _, _ = self.run_tool("--enable", str(path))
        self.assertEqual(code, 0)


class Output(Base):
    def test_output_file(self) -> None:
        path = self.write("Bookmarks", chrome_fixture())
        target = self.tmp / "out.html"
        code, out, _ = self.run_tool("--enable", "--output", str(target), str(path))
        self.assertEqual(code, 0)
        self.assertEqual(out, "")
        self.assertTrue(target.read_text(encoding="utf-8").startswith("<!DOCTYPE"))

    def test_output_overwrites_regular_file(self) -> None:
        path = self.write("Bookmarks", chrome_fixture())
        target = self.tmp / "out.html"
        target.write_text("old content that is much longer than needed " * 50, encoding="utf-8")
        code, _, _ = self.run_tool("--enable", "-o", str(target), str(path))
        self.assertEqual(code, 0)
        self.assertTrue(target.read_text(encoding="utf-8").startswith("<!DOCTYPE"))
        self.assertNotIn("old content", target.read_text(encoding="utf-8"))

    def test_output_symlink_refused(self) -> None:
        path = self.write("Bookmarks", chrome_fixture())
        victim = self.tmp / "victim.txt"
        victim.write_text("keep", encoding="utf-8")
        target = self.tmp / "out.html"
        target.symlink_to(victim)
        code, _, err = self.run_tool("--enable", "--output", str(target), str(path))
        self.assertEqual(code, 2)
        self.assertIn("symbolic link", err)
        self.assertEqual(victim.read_text(encoding="utf-8"), "keep")

    def test_output_dangling_symlink_refused(self) -> None:
        path = self.write("Bookmarks", chrome_fixture())
        target = self.tmp / "out.html"
        target.symlink_to(self.tmp / "nowhere")
        code, _, _ = self.run_tool("--enable", "--output", str(target), str(path))
        self.assertEqual(code, 2)
        self.assertFalse((self.tmp / "nowhere").exists())

    def test_output_fifo_refused(self) -> None:
        path = self.write("Bookmarks", chrome_fixture())
        target = self.tmp / "out.html"
        os.mkfifo(target)
        proc = subprocess.run(
            [sys.executable, str(TOOL), "--enable", "--output", str(target), str(path)],
            capture_output=True,
            text=True,
            timeout=20,
            check=False,
        )
        self.assertEqual(proc.returncode, 2)

    def test_output_directory_refused(self) -> None:
        path = self.write("Bookmarks", chrome_fixture())
        code, _, _ = self.run_tool("--enable", "--output", str(self.tmp), str(path))
        self.assertEqual(code, 2)

    def test_refuses_to_overwrite_input(self) -> None:
        path = self.write("Bookmarks", chrome_fixture())
        before = path.read_bytes()
        code, _, err = self.run_tool("--enable", "--output", str(path), str(path))
        self.assertEqual(code, 2)
        self.assertIn("overwrite", err)
        self.assertEqual(path.read_bytes(), before)

    def test_json_report_file(self) -> None:
        path = self.write("Bookmarks", chrome_fixture())
        report = self.tmp / "report.json"
        code, _, _ = self.run_tool("--enable", "--json-report", str(report), str(path))
        self.assertEqual(code, 0)
        data = json.loads(report.read_text(encoding="utf-8"))
        self.assertEqual(data["bookmarks"], 5)
        self.assertEqual(data["roots"], ["bookmark_bar", "other", "synced"])
        self.assertEqual(data["issues"], 0)

    def test_json_report_symlink_refused(self) -> None:
        path = self.write("Bookmarks", chrome_fixture())
        victim = self.tmp / "victim.txt"
        victim.write_text("keep", encoding="utf-8")
        report = self.tmp / "report.json"
        report.symlink_to(victim)
        code, _, _ = self.run_tool("--enable", "--json-report", str(report), str(path))
        self.assertEqual(code, 2)
        self.assertEqual(victim.read_text(encoding="utf-8"), "keep")

    def test_output_and_report_same_file(self) -> None:
        path = self.write("Bookmarks", chrome_fixture())
        same = str(self.tmp / "same")
        code, _, _ = self.run_tool("--enable", "--output", same, "--json-report", same, str(path))
        self.assertEqual(code, 2)

    def test_summary_counts(self) -> None:
        data = chrome_fixture()
        data["roots"]["other"]["children"].append(link("J", "javascript:alert(1)"))
        code, _, err = self.convert(data, "--summary")
        self.assertEqual(code, 0)
        self.assertIn("bookmarks exported: 5", err)
        self.assertIn("skipped unsafe URLs: 1", err)


class Source(unittest.TestCase):
    def test_spdx_header(self) -> None:
        for name in ("bookmarks_import.py", "test_bookmarks_import.py"):
            head = (HERE / name).read_text(encoding="utf-8").splitlines()[:2]
            self.assertIn("SPDX-License-Identifier: GPL-3.0-or-later", "\n".join(head))

    def test_stdlib_only(self) -> None:
        import ast

        tree = ast.parse(TOOL.read_text(encoding="utf-8"))
        mods = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                mods.update(alias.name.split(".")[0] for alias in node.names)
            elif isinstance(node, ast.ImportFrom) and node.module:
                mods.add(node.module.split(".")[0])
        self.assertLessEqual(mods, set(sys.stdlib_module_names) | {"__future__"})
        self.assertNotIn("socket", mods)


if __name__ == "__main__":
    unittest.main()
