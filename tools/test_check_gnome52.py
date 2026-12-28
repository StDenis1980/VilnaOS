#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Tests for tools/check_gnome52.py (deprecated extension APIs for GNOME 51/52).

All extensions, names and files here are invented.

Run: python3 tools/test_check_gnome52.py
"""

from __future__ import annotations

import contextlib
import io
import json
import os
import socket
import sys
import tempfile
import unittest
from pathlib import Path

sys.dont_write_bytecode = True
ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))

import check_gnome52 as cg  # noqa: E402  (after sys.path.insert above)

META_OK = {
    "uuid": "demo@example.org",
    "name": "Demo",
    "description": "An invented extension.",
    "shell-version": ["50", "51", "52"],
}


def run(*argv: str, env: dict[str, str] | None = None) -> tuple[int, str, str]:
    out, err = io.StringIO(), io.StringIO()
    old = dict(os.environ)
    try:
        os.environ.pop(cg.FLAG, None)
        if env:
            os.environ.update(env)
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            try:
                code = cg.main(list(argv))
            except SystemExit as exc:
                code = int(exc.code or 0)
    finally:
        os.environ.clear()
        os.environ.update(old)
    return code, out.getvalue(), err.getvalue()


class Tree:
    """A temporary repository with one invented extension."""

    def __init__(self, files: dict[str, str | bytes] | None = None) -> None:
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.ext = self.root / "shell-extension" / "demo@example.org"
        self.ext.mkdir(parents=True)
        self.write("metadata.json", json.dumps(META_OK))
        self.write("extension.js", "export default class Demo {\n    enable() {}\n}\n")
        for name, content in (files or {}).items():
            self.write(name, content)

    def write(self, name: str, content: str | bytes) -> Path:
        path = self.ext / name
        path.parent.mkdir(parents=True, exist_ok=True)
        if isinstance(content, bytes):
            path.write_bytes(content)
        else:
            path.write_text(content, encoding="utf-8")
        return path

    def check(self, *argv: str, env: dict[str, str] | None = None) -> tuple[int, str, str]:
        return run("--enable", "--root", str(self.root), *argv, env=env)

    def rules(self, *argv: str) -> list[str]:
        code, out, err = self.check("--json", *argv)
        if code == 2:
            raise AssertionError(err)
        return [f["rule"] for f in json.loads(out)["findings"]]

    def close(self) -> None:
        self.temp.cleanup()


class TreeCase(unittest.TestCase):
    files: dict[str, str | bytes] = {}

    def setUp(self) -> None:
        self.tree = Tree(self.files)
        self.addCleanup(self.tree.close)


class Flags(unittest.TestCase):
    def test_off_by_default(self) -> None:
        code, _, err = run()
        self.assertEqual(code, 2)
        self.assertIn("off", err)

    def test_flag_other_value_is_off(self) -> None:
        self.assertEqual(run(env={cg.FLAG: "yes"})[0], 2)

    def test_env_flag_enables(self) -> None:
        tree = Tree()
        self.addCleanup(tree.close)
        code, out, _ = run("--root", str(tree.root), env={cg.FLAG: "1"})
        self.assertEqual(code, 0)
        self.assertIn("0 errors", out)

    def test_help_works_when_off(self) -> None:
        code, out, _ = run("--help")
        self.assertEqual(code, 0)
        self.assertIn("--list-rules", out)

    def test_unknown_argument(self) -> None:
        self.assertEqual(run("--enable", "--no-such-option")[0], 2)

    def test_list_rules_works_when_off(self) -> None:
        code, out, _ = run("--list-rules")
        self.assertEqual(code, 0)
        for rule in cg.RULES:
            self.assertIn(rule.id, out)

    def test_list_rules_json(self) -> None:
        code, out, _ = run("--list-rules", "--json")
        self.assertEqual(code, 0)
        rules = json.loads(out)
        self.assertEqual(len(rules), len(cg.RULES))


class Catalog(unittest.TestCase):
    def test_ids_are_unique(self) -> None:
        ids = [rule.id for rule in cg.RULES]
        self.assertEqual(len(ids), len(set(ids)))

    def test_every_rule_has_an_https_source(self) -> None:
        for rule in cg.RULES:
            self.assertTrue(rule.source.startswith("https://"), rule.id)

    def test_sources_are_official(self) -> None:
        allowed = (
            "https://gjs.guide/",
            "https://gitlab.gnome.org/GNOME/",
            "https://release.gnome.org/",
        )
        for rule in cg.RULES:
            self.assertTrue(rule.source.startswith(allowed), rule.id)

    def test_status_and_level_values(self) -> None:
        for rule in cg.RULES:
            self.assertIn(rule.status, ("confirmed", "watch"))
            self.assertIn(rule.level, ("error", "warning"))

    def test_watch_rules_are_warnings(self) -> None:
        for rule in cg.RULES:
            if rule.status == "watch":
                self.assertEqual(rule.level, "warning", rule.id)

    def test_rules_about_52_are_watch(self) -> None:
        for rule in cg.RULES:
            if rule.target == "52":
                self.assertEqual(rule.status, "watch", rule.id)

    def test_patterns_compile(self) -> None:
        import re

        for rule in cg.RULES:
            if rule.pattern:
                re.compile(rule.pattern)


SAMPLES = {
    "st-vertical-removed": "const b = new St.BoxLayout({vertical: true});\n",
    "glsl-effect-removed": "class E extends Shell.GLSLEffect {}\n",
    "clutter-default-backend-removed": "const b = Clutter.get_default_backend();\n",
    "pointer-watcher-removed": (
        "import * as PW from 'resource:///org/gnome/shell/ui/pointerWatcher.js';\n"
    ),
    "async-disable": "export default class D {\n    async disable() {}\n}\n",
    "cogl-program-removed": "const p = new Cogl.Program();\n",
    "meta-rectangle-removed": "const r = new Meta.Rectangle();\n",
    "app-menu-button-removed": "const b = new Panel.AppMenuButton();\n",
    "dnd-switch-removed": "const s = new Calendar.DoNotDisturbSwitch();\n",
    "clutter-image-removed": "const i = new Clutter.Image();\n",
    "meta-display-functions-moved": "const a = Meta.get_window_actors(d);\n",
    "clutter-color-removed": "const c = new Clutter.Color();\n",
    "clutter-container-removed": "if (Clutter.Container === undefined) {}\n",
    "legacy-imports-removed": "const GLib = imports.gi.GLib;\n",
    "button-mask-renamed": "if (mask & St.ButtonMask.ONE) {}\n",
    "make-proxy-wrapper-call": "const P = Gio.DBus.makeProxyWrapper(xml);\n",
    "event-signals-deprecated": "actor.connect('key-press-event', () => {});\n",
    "popup-animation-argument": "this._menu.open(true);\n",
}


class Rules(TreeCase):
    def test_every_js_rule_has_a_sample(self) -> None:
        js_rules = {r.id for r in cg.RULES if r.kind != "metadata"}
        self.assertEqual(js_rules, set(SAMPLES))

    def test_clean_extension(self) -> None:
        code, out, _ = self.tree.check()
        self.assertEqual(code, 0)
        self.assertIn("2 files, 0 errors, 0 warnings", out)


def _make_rule_test(rule_id: str, sample: str):
    def test(self: Rules) -> None:
        self.tree.write("part.js", sample)
        self.assertIn(rule_id, self.tree.rules())

    return test


for _id, _sample in SAMPLES.items():
    setattr(Rules, "test_rule_" + _id.replace("-", "_"), _make_rule_test(_id, _sample))


class MorePatterns(TreeCase):
    def hits(self, source: str) -> list[str]:
        self.tree.write("part.js", source)
        return self.tree.rules()

    def test_vertical_property_assignment(self) -> None:
        self.assertIn("st-vertical-removed", self.hits("box.vertical = true;\n"))

    def test_vertical_deleted_is_not_a_use(self) -> None:
        self.assertNotIn("st-vertical-removed", self.hits("delete rest.vertical;\n"))

    def test_vertical_word_in_other_names(self) -> None:
        self.assertEqual(self.hits("const verticalBox = 1;\nlet a = w.maximized_vertically;\n"), [])

    def test_vertical_method_call_is_not_a_property(self) -> None:
        self.assertEqual(self.hits("x.vertical();\n"), [])

    def test_disable_assigned_async_arrow(self) -> None:
        self.assertIn("async-disable", self.hits("this.disable = async () => {};\n"))

    def test_proxy_wrapper_with_new(self) -> None:
        self.assertNotIn(
            "make-proxy-wrapper-call", self.hits("const P = new Gio.DBus.makeProxyWrapper(x);\n")
        )

    def test_proxy_wrapper_without_namespace(self) -> None:
        self.assertIn("make-proxy-wrapper-call", self.hits("const P = makeProxyWrapper(x);\n"))

    def test_cursor_tracker_moved(self) -> None:
        self.assertIn(
            "meta-display-functions-moved", self.hits("Meta.CursorTracker.get_for_display(d);\n")
        )

    def test_global_get_window_actors_is_current(self) -> None:
        self.assertEqual(self.hits("global.get_window_actors();\n"), [])

    def test_captured_event(self) -> None:
        self.assertIn("event-signals-deprecated", self.hits("a.connect('captured-event', f);\n"))

    def test_connect_object(self) -> None:
        self.assertIn(
            "event-signals-deprecated", self.hits("a.connectObject('scroll-event', f, this);\n")
        )

    def test_other_signal_names(self) -> None:
        self.assertEqual(
            self.hits("a.connect('notify::hover', f);\na.connect('clicked', f);\n"), []
        )

    def test_event_name_outside_connect(self) -> None:
        self.assertEqual(self.hits("const names = ['key-press-event'];\n"), [])

    def test_popup_animation_enum(self) -> None:
        self.assertIn(
            "popup-animation-argument", self.hits("m.close(BoxPointer.PopupAnimation.NONE);\n")
        )

    def test_popup_params_object(self) -> None:
        self.assertEqual(self.hits("m.close({animate: false});\n"), [])

    def test_pointer_watcher_in_a_comment(self) -> None:
        self.assertEqual(
            self.hits("// import 'resource:///org/gnome/shell/ui/pointerWatcher.js';\n"), []
        )

    def test_dynamic_import_of_pointer_watcher(self) -> None:
        self.assertIn(
            "pointer-watcher-removed",
            self.hits(
                "const m = await import('resource:///org/gnome/shell/ui/pointerWatcher.js');\n"
            ),
        )

    def test_other_module_named_alike(self) -> None:
        self.assertEqual(self.hits("import x from './pointerWatcher.js';\n"), [])

    def test_legacy_imports_property_of_object(self) -> None:
        self.assertEqual(self.hits("const x = other.imports.gi;\n"), [])


class CommentsAndStrings(TreeCase):
    def rules_of(self, source: str) -> list[str]:
        self.tree.write("part.js", source)
        return self.tree.rules()

    def test_line_comment(self) -> None:
        self.assertEqual(self.rules_of("// Shell.GLSLEffect and Meta.Rectangle\n"), [])

    def test_block_comment(self) -> None:
        self.assertEqual(self.rules_of("/*\n Meta.Rectangle\n imports.gi.GLib\n*/\n"), [])

    def test_single_quoted_string(self) -> None:
        self.assertEqual(self.rules_of("const s = 'Shell.GLSLEffect';\n"), [])

    def test_double_quoted_string(self) -> None:
        self.assertEqual(self.rules_of('const s = "Meta.Rectangle {vertical: true}";\n'), [])

    def test_escaped_quote_in_string(self) -> None:
        self.assertEqual(self.rules_of("const s = 'it\\'s Meta.Rectangle';\n"), [])

    def test_template_text(self) -> None:
        self.assertEqual(self.rules_of("const s = `Meta.Rectangle `;\n"), [])

    def test_template_substitution_is_code(self) -> None:
        self.assertIn(
            "meta-rectangle-removed", self.rules_of("const s = `x ${new Meta.Rectangle()} y`;\n")
        )

    def test_nested_template_in_substitution(self) -> None:
        src = "const s = `a ${`b ${Meta.Rectangle} c`} d Meta.Rectangle`;\n"
        self.assertEqual(self.rules_of(src), ["meta-rectangle-removed"])

    def test_regex_literal(self) -> None:
        self.assertEqual(self.rules_of("const re = /Meta\\.Rectangle|['\"]/g;\n"), [])

    def test_division_is_not_a_regex(self) -> None:
        self.assertIn(
            "meta-rectangle-removed", self.rules_of("const x = a / b; const r = Meta.Rectangle;\n")
        )

    def test_comment_markers_inside_strings(self) -> None:
        self.assertIn(
            "meta-rectangle-removed", self.rules_of("const u = 'http://x'; Meta.Rectangle;\n")
        )

    def test_line_numbers_survive_block_comments(self) -> None:
        self.tree.write("part.js", "/*\n\n*/\nMeta.Rectangle;\n")
        _, out, _ = self.tree.check("--json")
        found = [f for f in json.loads(out)["findings"] if f["rule"] == "meta-rectangle-removed"]
        self.assertEqual(found[0]["line"], 4)

    def test_unterminated_constructs_do_not_crash(self) -> None:
        for src in ("/* open", "'open", "`open ${", "/open", "}"):
            self.tree.write("part.js", src)
            self.assertIn(self.tree.check()[0], (0, 1))


class Metadata(TreeCase):
    def meta(self, data: object) -> None:
        self.tree.write("metadata.json", json.dumps(data))

    def test_missing_52(self) -> None:
        self.meta({**META_OK, "shell-version": ["50", "51"]})
        code, out, _ = self.tree.check()
        self.assertEqual(code, 0)
        self.assertIn("shell-version-52", out)
        self.assertNotIn("shell-version-51", out)

    def test_missing_51_and_52(self) -> None:
        self.meta({**META_OK, "shell-version": ["49", "50"]})
        self.assertEqual(sorted(self.tree.rules()), ["shell-version-51", "shell-version-52"])

    def test_minor_version_counts_as_major(self) -> None:
        self.meta({**META_OK, "shell-version": ["51.beta", "52.alpha"]})
        self.assertEqual(self.tree.rules(), [])

    def test_strict_makes_warnings_fail(self) -> None:
        self.meta({**META_OK, "shell-version": ["51"]})
        self.assertEqual(self.tree.check()[0], 0)
        self.assertEqual(self.tree.check("--strict")[0], 1)

    def test_invalid_json_is_only_a_note(self) -> None:
        self.tree.write("metadata.json", "{not json")
        code, out, _ = self.tree.check()
        self.assertEqual(code, 0)
        self.assertIn("not read as JSON", out)

    def test_duplicate_key_is_only_a_note(self) -> None:
        self.tree.write(
            "metadata.json", '{"uuid": "a", "uuid": "b", "shell-version": ["51", "52"]}'
        )
        code, out, _ = self.tree.check()
        self.assertEqual(code, 0)
        self.assertIn("not read as JSON", out)

    def test_top_level_array_is_a_note(self) -> None:
        self.tree.write("metadata.json", "[]")
        self.assertIn("not a JSON object", self.tree.check()[1])

    def test_no_shell_version_is_a_note(self) -> None:
        self.meta({"uuid": "demo@example.org"})
        self.assertIn("no shell-version array", self.tree.check()[1])

    def test_metadata_that_is_not_an_extension_is_skipped(self) -> None:
        other = self.tree.root / "other"
        other.mkdir()
        (other / "metadata.json").write_text('{"name": "not an extension"}', encoding="utf-8")
        _, out, _ = self.tree.check()
        self.assertIn("2 files", out)

    def test_line_of_shell_version(self) -> None:
        self.tree.write(
            "metadata.json", '{\n  "uuid": "demo@example.org",\n  "shell-version": ["51"]\n}\n'
        )
        _, out, _ = self.tree.check("--json")
        self.assertEqual(json.loads(out)["findings"][0]["line"], 3)


class Paths(TreeCase):
    def test_path_to_one_file(self) -> None:
        self.tree.write("bad.js", "Meta.Rectangle;\n")
        code, out, _ = self.tree.check("--path", "shell-extension/demo@example.org/bad.js")
        self.assertEqual(code, 1)
        self.assertIn("1 files", out)

    def test_path_to_folder(self) -> None:
        code, out, _ = self.tree.check("--path", str(self.tree.ext))
        self.assertEqual(code, 0)
        self.assertIn("2 files", out)

    def test_path_given_twice_is_counted_once(self) -> None:
        p = "shell-extension/demo@example.org/extension.js"
        self.assertIn("1 files", self.tree.check("--path", p, "--path", p)[1])

    def test_missing_path(self) -> None:
        code, _, err = self.tree.check("--path", "nope.js")
        self.assertEqual(code, 2)
        self.assertIn("cannot read", err)

    def test_other_suffix(self) -> None:
        self.tree.write("style.css", "a {}")
        self.assertEqual(
            self.tree.check("--path", "shell-extension/demo@example.org/style.css")[0], 2
        )

    def test_root_is_not_a_folder(self) -> None:
        self.assertEqual(run("--enable", "--root", str(self.tree.ext / "extension.js"))[0], 2)

    def test_node_modules_is_skipped(self) -> None:
        self.tree.write("node_modules/x.js", "Meta.Rectangle;\n")
        self.assertEqual(self.tree.check()[0], 0)

    def test_tests_outside_extension_folders_are_not_read(self) -> None:
        (self.tree.root / "shell-extension" / "t.test.js").write_text("Meta.Rectangle;\n")
        self.assertEqual(self.tree.check()[0], 0)


class Hostile(TreeCase):
    def test_symlink_file(self) -> None:
        target = self.tree.root / "outside.js"
        target.write_text("Meta.Rectangle;\n")
        (self.tree.ext / "link.js").symlink_to(target)
        code, _, err = self.tree.check()
        self.assertEqual(code, 2)
        self.assertIn("symbolic link", err)

    def test_symlink_given_as_path(self) -> None:
        link = self.tree.root / "alias.js"
        link.symlink_to(self.tree.ext / "extension.js")
        self.assertEqual(self.tree.check("--path", str(link))[0], 2)

    def test_symlink_folder_given_as_path(self) -> None:
        link = self.tree.root / "alias"
        link.symlink_to(self.tree.ext)
        self.assertEqual(self.tree.check("--path", str(link))[0], 2)

    def test_symlink_metadata_in_discovery_is_skipped(self) -> None:
        other = self.tree.root / "linked"
        other.mkdir()
        (other / "metadata.json").symlink_to(self.tree.ext / "metadata.json")
        self.assertEqual(self.tree.check()[0], 0)

    def test_fifo(self) -> None:
        os.mkfifo(self.tree.ext / "pipe.js")
        code, _, err = self.tree.check()
        self.assertEqual(code, 2)
        self.assertIn("not a regular file", err)

    def test_socket(self) -> None:
        sock = socket.socket(socket.AF_UNIX)
        self.addCleanup(sock.close)
        try:
            sock.bind(str(self.tree.ext / "sock.js"))
        except OSError:
            self.skipTest("cannot create a Unix socket here")
        self.assertEqual(self.tree.check()[0], 2)

    def test_directory_named_like_a_script_is_walked_as_a_folder(self) -> None:
        (self.tree.ext / "dir.js").mkdir()
        code, out, _ = self.tree.check("--path", "shell-extension/demo@example.org/dir.js")
        self.assertEqual(code, 0)
        self.assertIn("0 files", out)

    def test_invalid_utf8(self) -> None:
        self.tree.write("bad.js", b"// \xff\xfe\n")
        code, _, err = self.tree.check()
        self.assertEqual(code, 2)
        self.assertIn("not valid UTF-8", err)

    def test_nul_byte(self) -> None:
        self.tree.write("bad.js", b"const a = 1;\x00\n")
        code, _, err = self.tree.check()
        self.assertEqual(code, 2)
        self.assertIn("NUL", err)

    def test_bom_is_accepted(self) -> None:
        self.tree.write("bom.js", b"\xef\xbb\xbfMeta.Rectangle;\n")
        self.assertEqual(self.tree.check()[0], 1)

    def test_max_bytes(self) -> None:
        self.tree.write("big.js", "// " + "x" * 5000 + "\n")
        code, _, err = self.tree.check("--max-bytes", "1000")
        self.assertEqual(code, 2)
        self.assertIn("larger than", err)

    def test_max_files(self) -> None:
        code, _, err = self.tree.check("--max-files", "1")
        self.assertEqual(code, 2)
        self.assertIn("more than 1 files", err)

    def test_limits_must_be_positive(self) -> None:
        self.assertEqual(self.tree.check("--max-bytes", "0")[0], 2)
        self.assertEqual(self.tree.check("--max-files", "-3")[0], 2)

    def test_unreadable_file(self) -> None:
        if os.geteuid() == 0:
            self.skipTest("root reads files without permission")
        path = self.tree.write("secret.js", "Meta.Rectangle;\n")
        path.chmod(0)
        self.addCleanup(path.chmod, 0o644)
        self.assertEqual(self.tree.check()[0], 2)


class Output(TreeCase):
    files = {"bad.js": "Meta.Rectangle;\nactor.connect('scroll-event', f);\n"}

    def test_json_fields(self) -> None:
        code, out, _ = self.tree.check("--json")
        self.assertEqual(code, 1)
        data = json.loads(out)
        self.assertEqual(data["errors"], 1)
        self.assertEqual(data["warnings"], 1)
        first = data["findings"][0]
        for key in (
            "path",
            "line",
            "rule",
            "level",
            "status",
            "target",
            "message",
            "source",
            "text",
        ):
            self.assertIn(key, first)
        self.assertEqual(first["path"], "shell-extension/demo@example.org/bad.js")

    def test_text_output_names_the_source(self) -> None:
        _, out, _ = self.tree.check()
        self.assertIn("source: https://gjs.guide/extensions/upgrading/gnome-shell-49.html", out)
        self.assertIn("error: meta-rectangle-removed [confirmed]", out)

    def test_findings_are_sorted(self) -> None:
        self.tree.write("aaa.js", "Clutter.Color;\n")
        _, out, _ = self.tree.check("--json")
        paths = [(f["path"], f["line"]) for f in json.loads(out)["findings"]]
        self.assertEqual(paths, sorted(paths))


class RealRepo(unittest.TestCase):
    def test_the_repository_extensions_are_found(self) -> None:
        code, out, _ = run("--enable", "--json")
        self.assertIn(code, (0, 1))
        data = json.loads(out)
        self.assertGreaterEqual(data["files"], 2)


if __name__ == "__main__":
    unittest.main()
