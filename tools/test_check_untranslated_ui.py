#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Tests for tools/check_untranslated_ui.py (strings of the windows without translation).

Every fixture is a small invented repository in a temporary directory: window
code of the four areas and invented catalogues. No network, no root.

Run: python3 -m pytest -p no:cacheprovider tools/test_check_untranslated_ui.py
"""

from __future__ import annotations

import contextlib
import io
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.dont_write_bytecode = True
ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))

import check_untranslated_ui as cui  # noqa: E402  (after sys.path.insert above)

LANGS = cui.LANGUAGES

GUI = "gloxi/src/gloxi/gui/window.py"


def po(entries: dict[str, str], fuzzy: tuple[str, ...] = (), lang: str = "xx") -> str:
    out = [
        'msgid ""',
        'msgstr ""',
        f'"Language: {lang}\\n"',
        '"Content-Type: text/plain; charset=UTF-8\\n"',
        "",
    ]
    for msgid, msgstr in entries.items():
        if msgid in fuzzy:
            out.append("#, fuzzy")
        out.append(f"msgid {json.dumps(msgid, ensure_ascii=False)}")
        out.append(f"msgstr {json.dumps(msgstr, ensure_ascii=False)}")
        out.append("")
    return "\n".join(out)


class Fixture:
    """An invented repository with the folders of the four areas."""

    def __init__(self, base: Path) -> None:
        self.root = base
        for area in cui.AREAS:
            (base / area.sources[0]).mkdir(parents=True, exist_ok=True)
            (base / area.catalogues).mkdir(parents=True, exist_ok=True)

    def write(self, rel: str, text: str) -> Path:
        path = self.root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
        return path

    def catalogues(self, area: str, entries: dict[str, str], fuzzy: tuple[str, ...] = ()) -> None:
        spec = next(a for a in cui.AREAS if a.name == area)
        for lang in spec.languages:
            self.write(f"{spec.catalogues}/{lang}.po", po(entries, fuzzy, lang))

    def all_catalogues(self) -> None:
        for area in cui.AREAS:
            self.catalogues(area.name, {})


def run(*args: str, env: dict[str, str] | None = None) -> tuple[int, str, str]:
    out, err = io.StringIO(), io.StringIO()
    with (
        mock.patch.dict(os.environ, env or {}, clear=False),
        contextlib.redirect_stdout(out),
        contextlib.redirect_stderr(err),
    ):
        code = cui.main(list(args))
    return code, out.getvalue(), err.getvalue()


class Base(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.fx = Fixture(Path(self.tmp.name))
        self.fx.all_catalogues()

    def check(self, *args: str) -> tuple[int, str, str]:
        return run("--enable", "--root", str(self.fx.root), *args)

    def findings(self, *args: str) -> list[dict[str, object]]:
        _code, out, _err = self.check("--json", *args)
        return json.loads(out)["findings"]


class CommandLine(Base):
    def test_off_by_default(self) -> None:
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop(cui.ENABLE_ENV, None)
            code, _out, err = run("--root", str(self.fx.root))
        self.assertEqual(code, 2)
        self.assertIn(cui.ENABLE_ENV, err)

    def test_enabled_by_environment(self) -> None:
        code, out, _err = run("--root", str(self.fx.root), env={cui.ENABLE_ENV: "1"})
        self.assertEqual(code, 0)
        self.assertIn("0 errors", out)

    def test_help_works_when_off(self) -> None:
        code, out, _err = run("--help", env={cui.ENABLE_ENV: "0"})
        self.assertEqual(code, 0)
        self.assertIn("--enable", out)

    def test_unknown_option(self) -> None:
        code, _out, _err = self.check("--no-such-option")
        self.assertEqual(code, 2)

    def test_unknown_language(self) -> None:
        code, _out, err = self.check("--lang", "xx")
        self.assertEqual(code, 2)
        self.assertIn("unknown language", err)

    def test_missing_root(self) -> None:
        code, _out, err = run("--enable", "--root", str(self.fx.root / "nowhere"))
        self.assertEqual(code, 2)
        self.assertIn("cannot check", err)

    def test_enable_env_name(self) -> None:
        self.assertEqual(cui.ENABLE_ENV, "VILNA_CHECK_UNTRANSLATED_UI")

    def test_clean_fixture(self) -> None:
        self.fx.write(
            GUI, 'from gettext import gettext as _\nlabel = Gtk.Label(label=_("Open it"))\n'
        )
        self.fx.catalogues("gloxi", {"Open it": "translated"})
        code, out, _err = self.check("--summary")
        self.assertEqual(code, 0, out)
        self.assertIn("gloxi:", out)


class Unwrapped(Base):
    def unwrapped(self) -> list[dict[str, object]]:
        return [f for f in self.findings() if f["rule"] == "unwrapped"]

    def test_literal_in_keyword(self) -> None:
        self.fx.write(GUI, 'a = Gtk.Button(label="Save the draft")\n')
        found = self.unwrapped()
        self.assertEqual([f["text"] for f in found], ["Save the draft"])
        self.assertEqual(found[0]["line"], 1)

    def test_literal_in_setter(self) -> None:
        self.fx.write(GUI, 'row.set_subtitle("Nothing here yet")\n')
        self.assertEqual(len(self.unwrapped()), 1)

    def test_dialog_response_and_toast(self) -> None:
        self.fx.write(
            GUI,
            'dialog.add_response("ok", "Yes, go on")\ntoast = Adw.Toast(title="Saved now")\n'
            "overlay.add_toast(toast)\n",
        )
        self.assertEqual(
            sorted(str(f["text"]) for f in self.unwrapped()), ["Saved now", "Yes, go on"]
        )

    def test_accessible_label_and_notification(self) -> None:
        self.fx.write(
            GUI,
            'b.update_property([Gtk.AccessibleProperty.LABEL], ["Close the panel"])\n'
            'n = Gio.Notification.new("Backup finished")\n',
        )
        self.assertEqual(len(self.unwrapped()), 2)

    def test_placeholder_constructor(self) -> None:
        self.fx.write(GUI, 'entry = MessageInput("Type a message")\n')
        self.assertEqual([f["text"] for f in self.unwrapped()], ["Type a message"])

    def test_local_variable(self) -> None:
        self.fx.write(
            GUI,
            'def build():\n    text = "Try again later"\n    return Gtk.Label(label=text)\n',
        )
        found = self.unwrapped()
        self.assertEqual([(f["text"], f["line"]) for f in found], [("Try again later", 2)])

    def test_module_constant_of_another_module(self) -> None:
        self.fx.write("erase/src/vilna_erase/messages.py", 'HELLO = "Welcome to the tool"\n')
        self.fx.write(
            "erase/src/vilna_erase/gui.py",
            "from vilna_erase import messages\nx = Gtk.Label(label=messages.HELLO)\n",
        )
        found = self.unwrapped()
        self.assertEqual(
            [(f["path"], f["line"]) for f in found], [("erase/src/vilna_erase/messages.py", 1)]
        )

    def test_marked_constant_is_wrapped(self) -> None:
        self.fx.write("erase/src/vilna_erase/messages.py", 'HELLO = N_("Welcome to the tool")\n')
        self.fx.write(
            "erase/src/vilna_erase/gui.py",
            "from vilna_erase import messages\nx = Gtk.Label(label=_(messages.HELLO))\n",
        )
        self.fx.catalogues("erase", {"Welcome to the tool": "translated"})
        self.assertEqual(self.unwrapped(), [])

    def test_f_string_and_branches(self) -> None:
        self.fx.write(
            GUI,
            'a = Gtk.Label(label=f"Hello {name}")\n'
            'b = Gtk.Label(label=_("One") if flag else "Two words")\n'
            'c = Gtk.Label(label=text or "Fallback words")\n',
        )
        self.fx.catalogues("gloxi", {"One": "translated"})
        self.assertEqual(
            sorted(str(f["text"]) for f in self.unwrapped()),
            ["Fallback words", "Hello ", "Two words"],
        )

    def test_helper_methods(self) -> None:
        self.fx.write(GUI, 'self.show_error("Could not open it")\nself.toast("Done now")\n')
        self.assertEqual(len(self.unwrapped()), 2)

    def test_string_list(self) -> None:
        self.fx.write(GUI, 'model = Gtk.StringList.new(["First choice", _("Second choice")])\n')
        self.fx.catalogues("gloxi", {"Second choice": "translated"})
        self.assertEqual([f["text"] for f in self.unwrapped()], ["First choice"])

    def test_exit_code_1_when_found(self) -> None:
        self.fx.write(GUI, 'a = Gtk.Button(label="Save the draft")\n')
        code, out, _err = self.check()
        self.assertEqual(code, 1)
        self.assertIn("unwrapped", out)


class Ignored(Base):
    def unwrapped(self) -> list[dict[str, object]]:
        return [f for f in self.findings() if f["rule"] == "unwrapped"]

    def test_empty_punctuation_numbers_placeholders(self) -> None:
        self.fx.write(
            GUI,
            'a = Gtk.Label(label="")\n'
            'b = Gtk.Label(label="…")\n'
            'c = Gtk.Label(label="42 %")\n'
            'd = Gtk.Label(label="{name}: {n}")\n'
            'e = Gtk.Label(label="<b>%s</b>")\n',
        )
        self.assertEqual(self.unwrapped(), [])

    def test_icons_css_and_actions_are_not_text(self) -> None:
        self.fx.write(
            GUI,
            'a = Gtk.Button(icon_name="document-save-symbolic")\n'
            'a.add_css_class("suggested-action")\n'
            'a.set_action_name("win.save")\n'
            'stack.add_titled(child, "page-one", _("First page"))\n',
        )
        self.fx.catalogues("gloxi", {"First page": "translated"})
        self.assertEqual(self.unwrapped(), [])

    def test_argparse_description_is_not_a_window(self) -> None:
        self.fx.write(
            "backup/src/vilna_backup/cli.py", 'p = argparse.ArgumentParser(description="A tool")\n'
        )
        self.assertEqual(self.unwrapped(), [])

    def test_code_outside_the_windows_is_not_scanned_for_sinks(self) -> None:
        self.fx.write("gloxi/src/gloxi/cli.py", 'a = Gtk.Label(label="Not a window")\n')
        self.assertEqual(self.unwrapped(), [])

    def test_noqa_marker_on_the_line_and_above(self) -> None:
        self.fx.write(
            GUI,
            'a = Gtk.Label(label="Kept as is")  # noqa: untranslated\n'
            "# noqa: untranslated\n"
            'b = Gtk.Label(label="Also kept")\n',
        )
        self.assertEqual(self.unwrapped(), [])

    def test_allowlist(self) -> None:
        self.fx.write(GUI, 'a = Gtk.Label(label="Gloxi")\n')
        self.assertEqual(self.unwrapped(), [])
        self.assertTrue(all(reason for _p, _t, reason in cui.ALLOWLIST))

    def test_allowlist_is_per_file(self) -> None:
        self.fx.write("backup/src/vilna_backup/gui.py", 'a = Gtk.Label(label="Gloxi")\n')
        self.assertEqual(len(self.unwrapped()), 1)


class Catalogues(Base):
    def rules(self, *args: str) -> list[tuple[str, str]]:
        return [(str(f["rule"]), str(f["language"])) for f in self.findings(*args)]

    def test_missing_entry(self) -> None:
        self.fx.write(GUI, '_("Open it")\n')
        found = self.rules("--lang", "uk")
        self.assertEqual(found, [("missing", "uk")])

    def test_empty_msgstr(self) -> None:
        self.fx.write(GUI, 'N_("Open it")\n')
        self.fx.catalogues("gloxi", {"Open it": "done"})
        self.fx.write("gloxi/po/es.po", po({"Open it": ""}, lang="es"))
        self.assertEqual(self.rules(), [("untranslated", "es")])

    def test_fuzzy(self) -> None:
        self.fx.write(GUI, '_("Open it")\n')
        self.fx.catalogues("gloxi", {"Open it": "done"})
        self.fx.write("gloxi/po/pl.po", po({"Open it": "done"}, ("Open it",), "pl"))
        self.assertEqual(self.rules(), [("fuzzy", "pl")])

    def test_missing_catalogue(self) -> None:
        self.fx.write(GUI, '_("Open it")\n')
        self.fx.catalogues("gloxi", {"Open it": "done"})
        (self.fx.root / "gloxi/po/de.po").unlink()
        found = self.findings()
        self.assertEqual([(f["rule"], f["language"]) for f in found], [("missing", "de")])

    def test_multiline_translation_counts(self) -> None:
        self.fx.write(GUI, '_("Open it")\n')
        self.fx.catalogues("gloxi", {"Open it": "done"})
        self.fx.write(
            "gloxi/po/fr.po", 'msgid ""\nmsgstr ""\n\nmsgid "Open it"\nmsgstr ""\n"Ouvre"\n'
        )
        self.assertEqual(self.rules(), [])

    def test_translated_later_constant(self) -> None:
        self.fx.write(
            "sandro/src/sandro/dialog.py",
            'TITLE = "Allow this item"\nLABELS = {"a": "Allow later"}\n'
            "def show():\n    x = _(TITLE)\n    y = _(LABELS[k])\n",
        )
        found = [f for f in self.findings("--area", "sandro") if f["language"] == "uk"]
        self.assertEqual(sorted(str(f["text"]) for f in found), ["Allow later", "Allow this item"])

    def test_function_returning_a_label(self) -> None:
        self.fx.write(
            "sandro/src/sandro/dialog.py",
            'LABELS = {"a": "Allow later"}\n'
            "def choice_label(c):\n    return LABELS[c]\n"
            "def show(c):\n    return _(choice_label(c))\n",
        )
        found = [f for f in self.findings("--area", "sandro", "--lang", "es")]
        self.assertEqual([f["text"] for f in found], ["Allow later"])

    def test_obsolete_entry_does_not_count(self) -> None:
        self.fx.write(GUI, '_("Open it")\n')
        self.fx.catalogues("gloxi", {"Open it": "done"})
        self.fx.write(
            "gloxi/po/it.po", 'msgid ""\nmsgstr ""\n\n#~ msgid "Open it"\n#~ msgstr "Apri"\n'
        )
        self.assertEqual(self.rules(), [("missing", "it")])

    def test_area_filter(self) -> None:
        self.fx.write(GUI, '_("Open it")\n')
        self.assertEqual(self.findings("--area", "backup"), [])


UI = """\
<?xml version="1.0" encoding="UTF-8"?>
<interface>
  <object class="GtkLabel">
    <property name="label"{flag}>Hello there</property>
    <property name="tooltip-text">A tip</property>
  </object>
</interface>
"""


class BuilderFiles(Base):
    def test_untranslatable_property(self) -> None:
        self.fx.write("backup/src/vilna_backup/window.ui", UI.format(flag=""))
        found = [f for f in self.findings() if f["rule"] == "unwrapped"]
        self.assertEqual(sorted(str(f["text"]) for f in found), ["A tip", "Hello there"])

    def test_translatable_property_is_looked_up(self) -> None:
        self.fx.write(
            "backup/src/vilna_backup/window.ui",
            UI.format(flag=' translatable="yes"').replace(
                '<property name="tooltip-text">A tip</property>',
                '<property name="tooltip-text" translatable="yes">A tip</property>',
            ),
        )
        found = self.findings("--lang", "uk")
        self.assertEqual(
            sorted((str(f["rule"]), str(f["text"])) for f in found),
            [("missing", "A tip"), ("missing", "Hello there")],
        )
        self.fx.catalogues("backup", {"Hello there": "x", "A tip": "y"})
        self.assertEqual(self.findings(), [])

    def test_doctype_is_refused(self) -> None:
        self.fx.write(
            "backup/src/vilna_backup/window.ui",
            '<?xml version="1.0"?>\n<!DOCTYPE a [<!ENTITY x "y">]>\n<interface/>\n',
        )
        code, _out, err = self.check()
        self.assertEqual(code, 2)
        self.assertIn("DTD", err)

    def test_broken_xml(self) -> None:
        self.fx.write("backup/src/vilna_backup/window.ui", "<interface>\n")
        code, _out, err = self.check()
        self.assertEqual(code, 2)
        self.assertIn("cannot parse XML", err)


class HostileInput(Base):
    def test_syntax_error(self) -> None:
        self.fx.write(GUI, "def broken(:\n")
        code, _out, err = self.check()
        self.assertEqual(code, 2)
        self.assertIn("cannot parse Python", err)

    def test_not_utf8(self) -> None:
        (self.fx.write(GUI, "") and (self.fx.root / GUI)).write_bytes(b"x = '\xff\xfe'\n")
        code, _out, err = self.check()
        self.assertEqual(code, 2)
        self.assertIn("UTF-8", err)

    def test_nul_byte(self) -> None:
        (self.fx.write(GUI, "") and (self.fx.root / GUI)).write_bytes(b"x = 1\x00\n")
        code, _out, err = self.check()
        self.assertEqual(code, 2)
        self.assertIn("NUL", err)

    def test_symlink_is_not_followed(self) -> None:
        outside = Path(self.tmp.name).parent / "d335-outside.py"
        outside.write_text("a = 1\n", encoding="utf-8")
        self.addCleanup(outside.unlink)
        self.fx.write(GUI, "")
        (self.fx.root / GUI).unlink()
        (self.fx.root / GUI).symlink_to(outside)
        code, _out, err = self.check()
        self.assertEqual(code, 2)
        self.assertIn("symbolic link", err)

    def test_too_large(self) -> None:
        self.fx.write(GUI, "# " + "a" * (cui.MAX_FILE_BYTES + 10) + "\n")
        code, _out, err = self.check()
        self.assertEqual(code, 2)
        self.assertIn("larger", err)

    def test_bad_po(self) -> None:
        self.fx.write("gloxi/po/uk.po", 'msgid "unterminated\n')
        code, _out, err = self.check()
        self.assertEqual(code, 2)
        self.assertIn(".po", err)

    def test_control_characters_are_escaped(self) -> None:
        self.fx.write(GUI, 'a = Gtk.Label(label="Bad \\x1b[31m text")\n')
        _code, out, _err = self.check()
        self.assertNotIn("\x1b", out)
        self.assertIn("Bad ?[31m text", out)

    def test_deep_nesting(self) -> None:
        self.fx.write(GUI, "x = " + "(" * 500 + "1" + ")" * 500 + "\n")
        code, _out, _err = self.check()
        self.assertIn(code, (0, 2))


class RealRepository(unittest.TestCase):
    def test_runs_on_this_repository(self) -> None:
        code, out, _err = run("--enable", "--summary")
        self.assertIn(code, (0, 1))
        self.assertIn("files checked", out)


if __name__ == "__main__":
    unittest.main()
