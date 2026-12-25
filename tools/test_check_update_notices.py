#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Tests for tools/check_update_notices.py (the linter of the update notice).

Every fixture is built in a temporary directory from the update notice that
origin/main ships (obs/packages/vilna-branding/vilna-update-notice), with one
change at a time. No network, no root, nothing is imported from the notice.

Run: python3 tools/test_check_update_notices.py
"""

from __future__ import annotations

import ast
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.dont_write_bytecode = True
ROOT = Path(__file__).resolve().parent.parent
TOOL = ROOT / "tools" / "check_update_notices.py"
REAL = ROOT / "obs" / "packages" / "vilna-branding" / "vilna-update-notice"
ENABLE_ENV = "VILNA_CHECK_UPDATE_NOTICES"

sys.path.insert(0, str(ROOT / "tools"))

import check_update_notices as cun  # noqa: E402  (after sys.path.insert above)

LANGS = [
    "uk",
    "en",
    "es",
    "pl",
    "de",
    "fr",
    "it",
    "ro",
    "cs",
    "lt",
    "ca",
    "ca@valencia",
    "gl",
    "eu",
    "pt",
]


def shipped() -> str:
    return REAL.read_text(encoding="utf-8")


def texts_of(source: str) -> dict[str, tuple[str, ...]]:
    tree = ast.parse(source)
    for node in tree.body:
        if isinstance(node, ast.Assign) and any(
            isinstance(t, ast.Name) and t.id == "TEXT" for t in node.targets
        ):
            return ast.literal_eval(node.value)
    raise AssertionError("no TEXT")


def render(table: dict[str, object]) -> str:
    lines = ["# fixture", "TEXT = {"]
    for key, values in table.items():
        lines.append(f"    {key!r}: {values!r},")
    lines.append("}")
    return "\n".join(lines) + "\n"


def changed(lang: str, index: int, value: object) -> dict[str, object]:
    table: dict[str, object] = dict(texts_of(shipped()))
    row = list(table[lang])  # type: ignore[call-overload]
    row[index] = value
    table[lang] = tuple(row)
    return table


class Run:
    def __init__(self, code: int, out: str, err: str) -> None:
        self.code = code
        self.out = out
        self.err = err

    @property
    def text(self) -> str:
        return self.out + self.err


def run(*args: str, env_flag: str | None = None, cwd: str | None = None) -> Run:
    env = dict(os.environ)
    env.pop(ENABLE_ENV, None)
    if env_flag is not None:
        env[ENABLE_ENV] = env_flag
    proc = subprocess.run(
        [sys.executable, str(TOOL), *args],
        capture_output=True,
        text=True,
        env=env,
        timeout=60,
        check=False,
        cwd=cwd,
    )
    return Run(proc.returncode, proc.stdout, proc.stderr)


class Base(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp(prefix="check-update-notices-"))

    def tearDown(self) -> None:
        for path in sorted(self.tmp.rglob("*"), reverse=True):
            if path.is_dir() and not path.is_symlink():
                path.rmdir()
            else:
                path.unlink()
        self.tmp.rmdir()

    def write(self, text: str, name: str = "notice") -> str:
        path = self.tmp / name
        path.write_text(text, encoding="utf-8")
        return str(path)

    def write_bytes(self, data: bytes, name: str = "notice") -> str:
        path = self.tmp / name
        path.write_bytes(data)
        return str(path)

    def check(self, text: str, *args: str) -> Run:
        return run("--enable", *args, self.write(text))

    def check_table(self, table: dict[str, object], *args: str) -> Run:
        return self.check(render(table), *args)

    def assertClean(self, result: Run) -> None:  # noqa: N802
        self.assertEqual(result.code, 0, result.text)
        self.assertIn("0 errors, 0 warnings", result.out)

    def assertError(self, result: Run, rule: str, fragment: str = "") -> None:  # noqa: N802
        self.assertEqual(result.code, 1, result.text)
        lines = [line for line in result.err.splitlines() if f" error: {rule}: " in line]
        self.assertTrue(lines, f"no {rule} error in:\n{result.text}")
        if fragment:
            self.assertTrue(any(fragment in line for line in lines), f"{fragment!r} not in {lines}")

    def assertWarning(self, result: Run, rule: str, fragment: str = "") -> None:  # noqa: N802
        self.assertEqual(result.code, 0, result.text)
        lines = [line for line in result.err.splitlines() if f" warning: {rule}: " in line]
        self.assertTrue(lines, f"no {rule} warning in:\n{result.text}")
        if fragment:
            self.assertTrue(any(fragment in line for line in lines), f"{fragment!r} not in {lines}")


class TestClean(Base):
    def test_shipped_notice_is_clean(self) -> None:
        result = run("--enable", cwd=str(ROOT))
        self.assertClean(result)
        self.assertIn("1 files checked", result.out)

    def test_shipped_notice_strict_is_clean(self) -> None:
        self.assertClean(run("--enable", "--strict", cwd=str(ROOT)))

    def test_fixture_copy_is_clean(self) -> None:
        self.assertClean(self.check(shipped()))

    def test_rendered_fixture_is_clean(self) -> None:
        self.assertClean(self.check_table(dict(texts_of(shipped()))))

    def test_language_list_matches_the_existing_test(self) -> None:
        self.assertEqual(sorted(cun.LANGUAGES), sorted(LANGS))
        self.assertEqual(len(cun.LANGUAGES), 15)

    def test_annotated_assignment(self) -> None:
        source = render(dict(texts_of(shipped()))).replace("TEXT = {", "TEXT: dict = {", 1)
        self.assertClean(self.check(source))

    def test_implicit_concatenation(self) -> None:
        source = shipped().replace('"Restart",', '"Re" "start",', 1)
        self.assertIn('"Re" "start"', source)
        self.assertClean(self.check(source))

    def test_bom_is_allowed(self) -> None:
        self.assertClean(run("--enable", self.write_bytes(b"\xef\xbb\xbf" + shipped().encode())))

    def test_catalan_and_valencian_may_share_a_string(self) -> None:
        table = texts_of(shipped())
        self.assertEqual(table["ca"][2], table["ca@valencia"][2])
        self.assertClean(self.check(shipped()))

    def test_two_files(self) -> None:
        a = self.write(shipped(), "a")
        b = self.write(shipped(), "b")
        result = run("--enable", a, b)
        self.assertEqual(result.code, 0, result.text)
        self.assertIn("2 files checked", result.out)


class TestFlags(Base):
    def test_off_by_default(self) -> None:
        result = run(cwd=str(ROOT))
        self.assertEqual(result.code, 2, result.text)
        self.assertIn("is off", result.err)

    def test_env_flag_other_values_do_not_enable(self) -> None:
        for value in ("0", "", "yes", "true"):
            with self.subTest(value=value):
                self.assertEqual(run(env_flag=value, cwd=str(ROOT)).code, 2)

    def test_env_flag_enables(self) -> None:
        self.assertEqual(run(env_flag="1", cwd=str(ROOT)).code, 0)

    def test_help(self) -> None:
        for flag in ("--help", "-h"):
            result = run(flag)
            self.assertEqual(result.code, 0, result.text)
            self.assertIn("--enable", result.out)

    def test_unknown_option(self) -> None:
        result = run("--enable", "--bogus")
        self.assertEqual(result.code, 2, result.text)
        self.assertIn("unknown option", result.err)

    def test_strict_turns_warnings_into_failure(self) -> None:
        self.assertWarning(
            self.check_table(changed("uk", 1, "Ваші  файли не зміняться.")),
            "whitespace",
            "two spaces",
        )
        strict = self.check_table(changed("uk", 1, "Ваші  файли не зміняться."), "--strict")
        self.assertEqual(strict.code, 1, strict.text)

    def test_double_dash_ends_options(self) -> None:
        path = self.write(shipped())
        self.assertEqual(run("--enable", "--", path).code, 0)


class TestLanguages(Base):
    def test_missing_language(self) -> None:
        for lang in LANGS:
            with self.subTest(lang=lang):
                table = dict(texts_of(shipped()))
                del table[lang]
                self.assertError(self.check_table(table), "missing-language", lang)

    def test_unknown_language(self) -> None:
        table = dict(texts_of(shipped()))
        table["ja"] = table["en"]
        self.assertError(self.check_table(table), "unknown-language", "ja")

    def test_wrong_case_of_a_language_code(self) -> None:
        table = dict(texts_of(shipped()))
        table["UK"] = table.pop("uk")
        result = self.check_table(table)
        self.assertError(result, "unknown-language", "UK")
        self.assertError(result, "missing-language", "uk")

    def test_duplicate_language(self) -> None:
        source = render(dict(texts_of(shipped())))
        source = source.replace("\n}\n", "    'uk': ('a', 'b', 'c', 'd', 'e', 'f'),\n}\n", 1)
        self.assertError(self.check(source), "duplicate-language", "uk")

    def test_duplicate_language_later_value_is_checked_too(self) -> None:
        source = render(dict(texts_of(shipped())))
        source = source.replace("\n}\n", "    'uk': ('a', 'btrfs', 'c', 'd', 'e', 'f'),\n}\n", 1)
        result = self.check(source)
        self.assertError(result, "duplicate-language")
        self.assertError(result, "jargon", "btrfs")

    def test_empty_string(self) -> None:
        for index in range(6):
            with self.subTest(index=index):
                self.assertError(self.check_table(changed("pl", index, "")), "empty")

    def test_blank_string(self) -> None:
        self.assertError(self.check_table(changed("de", 0, "   ")), "empty")

    def test_wrong_number_of_texts(self) -> None:
        table = dict(texts_of(shipped()))
        table["fr"] = tuple(texts_of(shipped())["fr"])[:5]
        self.assertError(self.check_table(table), "structure", "5 texts, expected 6")
        table["fr"] = tuple(texts_of(shipped())["fr"]) + ("extra",)
        self.assertError(self.check_table(table), "structure", "7 texts, expected 6")

    def test_untranslated_english(self) -> None:
        english = texts_of(shipped())["en"]
        for lang in ("es", "cs", "eu"):
            with self.subTest(lang=lang):
                self.assertError(
                    self.check_table(changed(lang, 2, english[2])), "untranslated", lang
                )

    def test_untranslated_ignoring_case_and_punctuation(self) -> None:
        self.assertError(self.check_table(changed("it", 0, "an update is ready!")), "untranslated")


class TestJargon(Base):
    def test_jargon_words(self) -> None:
        words = [
            "btrfs",
            "BTRFS",
            "Btrfs",
            "snapshot",
            "Snapshots",
            "SNAPSHOT",
            "snapper",
            "transactional",
            "transactional-update",
            "Transactional",
            "rollback",
            "ostree",
            "GRUB",
            "systemd",
            "zypper",
            "RPM",
            "Flatpak",
            "subvolume",
        ]
        for word in words:
            with self.subTest(word=word):
                self.assertError(
                    self.check_table(changed("en", 1, f"The update uses {word} now.")),
                    "jargon",
                )

    def test_localized_snapshot_words(self) -> None:
        cases = {
            "uk": ["знімок", "Знімки", "снапшот"],
            "es": ["instantánea"],
            "pl": ["migawka", "migawki"],
            "de": ["Schnappschuss"],
            "fr": ["instantané"],
            "it": ["istantanea"],
            "ro": ["instantaneu"],
            "cs": ["snímek", "snímky"],
            "lt": ["momentinė"],
            "ca": ["instantània"],
            "pt": ["instantâneo"],
        }
        for lang, words in cases.items():
            for word in words:
                with self.subTest(lang=lang, word=word):
                    self.assertError(
                        self.check_table(changed(lang, 5, f"Text {word} text.")), "jargon"
                    )

    def test_jargon_in_every_field(self) -> None:
        for index in range(6):
            with self.subTest(index=index):
                self.assertError(self.check_table(changed("gl", index, "snapshot")), "jargon")

    def test_jargon_in_a_cyrillic_text(self) -> None:
        self.assertError(self.check_table(changed("uk", 1, "Збережено як snapshot.")), "jargon")

    def test_lookalike_letters(self) -> None:
        self.assertError(self.check_table(changed("en", 1, "Saved as a \u0455napshot.")), "jargon")

    def test_jargon_inside_a_word_is_not_flagged(self) -> None:
        # Matched from the start of a word only.
        self.assertClean(self.check_table(changed("en", 1, "The corpus is fine.")))

    def test_basque_argazki_is_a_warning(self) -> None:
        self.assertWarning(
            self.check_table(changed("eu", 1, "Argazki bat gorde da.")), "jargon", "argazki"
        )


class TestPlaceholders(Base):
    def put(self, lang: str, index: int, english: str, translated: str) -> Run:
        table: dict[str, object] = {
            # Every language gets the English placeholders added to its own text,
            # so that only the placeholders differ, not the language.
            code: tuple(f"{text} {english}" if i == index else text for i, text in enumerate(row))
            for code, row in texts_of(shipped()).items()
        }
        row = list(table[lang])  # type: ignore[call-overload]
        row[index] = f"{texts_of(shipped())[lang][index]} {translated}"
        table[lang] = tuple(row)
        return self.check_table(table)

    def test_same_named_placeholder(self) -> None:
        self.assertClean(
            self.put("uk", 1, "Ready in {minutes} minutes.", "Готово за {minutes} хв.")
        )

    def test_missing_placeholder(self) -> None:
        self.assertError(
            self.put("uk", 1, "Ready in {minutes} minutes.", "Готово за кілька хвилин."),
            "placeholder",
            "{minutes}",
        )

    def test_extra_placeholder(self) -> None:
        self.assertError(
            self.put("es", 1, "Ready soon.", "Lista en {minutes} minutos."), "placeholder"
        )

    def test_misspelled_placeholder(self) -> None:
        self.assertError(
            self.put("pl", 1, "Ready in {minutes} minutes.", "Gotowe za {minuty} minut."),
            "placeholder",
            "{minuty}",
        )

    def test_repeated_placeholder_count(self) -> None:
        self.assertError(self.put("de", 1, "{n} of {n}", "{n} von vielen"), "placeholder", "x2")

    def test_numbered_fields(self) -> None:
        self.assertClean(self.put("fr", 1, "{0} and {1}", "{1} et {0}"))
        self.assertError(self.put("fr", 1, "{0} and {1}", "{0} et rien"), "placeholder")

    def test_printf_fields(self) -> None:
        self.assertClean(self.put("cs", 1, "Ready in %d minutes.", "Připraveno za %d minut."))
        self.assertError(
            self.put("cs", 1, "Ready in %d minutes.", "Připraveno za %s minut."), "placeholder"
        )
        self.assertError(
            self.put("cs", 1, "Ready in %(n)d minutes.", "Připraveno za %(m)d minut."),
            "placeholder",
        )

    def test_broken_braces(self) -> None:
        for bad in ("Ready {minutes", "Ready minutes}", "Ready {minutes}}"):
            with self.subTest(text=bad):
                self.assertError(self.check_table(changed("en", 1, bad)), "placeholder", "broken")

    def test_escaped_braces_are_fine(self) -> None:
        self.assertClean(self.check_table(changed("en", 1, "Ready {{soon}}.")))

    def test_plain_percent_is_fine(self) -> None:
        self.assertClean(self.check_table(changed("en", 1, "It is 50 % done.")))

    def test_attribute_placeholder_is_broken(self) -> None:
        self.assertError(self.check_table(changed("en", 1, "Ready {a.b}")), "placeholder")


class TestButtonsAndLength(Base):
    def test_button_too_long(self) -> None:
        self.assertError(
            self.check_table(changed("lt", 2, "Paleisti kompiuterį iš naujo dabar")),
            "button-length",
        )

    def test_button_at_the_limit(self) -> None:
        label = "Paleisti iš naujo xx"
        self.assertEqual(len(label), 20)
        table = changed("en", 2, "Restart now")
        row = list(table["lt"])  # type: ignore[call-overload]
        row[2] = label
        table["lt"] = tuple(row)
        result = self.check_table(table)
        self.assertNotIn("more than 20", result.err)
        self.assertError(
            self.check_table(changed("lt", 2, label + "x")), "button-length", "more than 20"
        )

    def test_button_much_longer_than_english_warns(self) -> None:
        # "Later" has 5 characters; twice plus 4 is 14.
        self.assertWarning(self.check_table(changed("eu", 3, "Geroago itxaron")), "button-length")

    def test_button_trailing_punctuation(self) -> None:
        for label in ("Restart.", "Restart!", "Restart\u2026", "Restart:"):
            with self.subTest(label=label):
                self.assertError(self.check_table(changed("en", 2, label)), "button-punctuation")

    def test_button_all_capitals_warns(self) -> None:
        self.assertWarning(self.check_table(changed("en", 2, "RESTART")), "button-capitals")

    def test_same_label_on_both_buttons(self) -> None:
        self.assertError(self.check_table(changed("es", 3, "Reiniciar")), "button-same")

    def test_title_too_long(self) -> None:
        self.assertError(self.check_table(changed("en", 0, "An update is ready " * 4)), "length")

    def test_body_too_long(self) -> None:
        self.assertError(self.check_table(changed("en", 5, "Your computer works. " * 12)), "length")

    def test_failed_title_too_long(self) -> None:
        self.assertError(
            self.check_table(changed("en", 4, "The update was not installed " * 3)), "length"
        )


class TestCharacters(Base):
    def test_bidi_and_invisible(self) -> None:
        for ch in ("\u202e", "\u200b", "\u00ad", "\ufeff", "\u2066"):
            with self.subTest(ch=repr(ch)):
                self.assertError(
                    self.check_table(changed("en", 1, f"It takes{ch} effect later.")),
                    "characters",
                )

    def test_line_break_in_a_button(self) -> None:
        self.assertError(self.check_table(changed("en", 2, "Re\nstart")), "characters")

    def test_edge_whitespace(self) -> None:
        self.assertError(self.check_table(changed("en", 0, " An update is ready")), "whitespace")

    def test_not_nfc_warns(self) -> None:
        self.assertWarning(self.check_table(changed("es", 3, "Ma\u0301s tarde")), "normalization")


class TestStructure(Base):
    def test_no_text(self) -> None:
        self.assertError(self.check("X = 1\n"), "structure", "no top-level TEXT")

    def test_text_not_a_dict(self) -> None:
        self.assertError(self.check("TEXT = ['a']\n"), "structure", "not a literal dictionary")

    def test_text_computed(self) -> None:
        self.assertError(self.check("TEXT = dict()\n"), "structure", "not a literal dictionary")

    def test_text_assigned_twice(self) -> None:
        source = render(dict(texts_of(shipped()))) + "TEXT = {}\n"
        self.assertError(self.check(source), "structure", "more than once")

    def test_text_augmented(self) -> None:
        self.assertError(self.check("TEXT = {}\nTEXT |= {}\n"), "structure")

    def test_non_literal_value(self) -> None:
        source = shipped().replace('"Later",', '"La" + "ter",', 1)
        self.assertIn('"La" + "ter"', source)
        self.assertError(self.check(source), "structure", "not a literal string")

    def test_value_not_a_tuple(self) -> None:
        lines = render(dict(texts_of(shipped()))).splitlines()
        out = ["    'ro': 'text'," if line.startswith("    'ro':") else line for line in lines]
        self.assertError(self.check("\n".join(out) + "\n"), "structure", "not a literal tuple")

    def test_syntax_error(self) -> None:
        self.assertError(self.check("TEXT = {\n"), "syntax")

    def test_not_utf8(self) -> None:
        result = run("--enable", self.write_bytes(shipped().encode() + b"\n# \xff\xfe\n"))
        self.assertError(result, "encoding")

    def test_does_not_run_the_script(self) -> None:
        marker = self.tmp / "ran"
        source = f"open({str(marker)!r}, 'w').close()\n" + render(dict(texts_of(shipped())))
        self.assertClean(self.check(source))
        self.assertFalse(marker.exists())


class TestInputs(Base):
    def test_missing_file(self) -> None:
        result = run("--enable", str(self.tmp / "nope"))
        self.assertEqual(result.code, 2, result.text)
        self.assertIn("cannot check", result.err)

    def test_symlink_is_not_followed(self) -> None:
        target = self.write(shipped(), "real")
        link = self.tmp / "link"
        link.symlink_to(target)
        result = run("--enable", str(link))
        self.assertEqual(result.code, 2, result.text)
        self.assertIn("symbolic link", result.err)

    def test_directory(self) -> None:
        result = run("--enable", str(self.tmp))
        self.assertEqual(result.code, 2, result.text)
        self.assertIn("not a regular file", result.err)

    def test_fifo_does_not_hang(self) -> None:
        fifo = self.tmp / "fifo"
        os.mkfifo(fifo)
        result = run("--enable", str(fifo))
        self.assertEqual(result.code, 2, result.text)

    def test_oversized(self) -> None:
        data = shipped().encode() + b"# " + b"x" * (cun.MAX_FILE_BYTES + 10) + b"\n"
        result = run("--enable", self.write_bytes(data))
        self.assertEqual(result.code, 2, result.text)
        self.assertIn("larger than", result.err)

    def test_nul_byte(self) -> None:
        result = run("--enable", self.write_bytes(shipped().encode() + b"\x00"))
        self.assertEqual(result.code, 2, result.text)

    def test_deeply_nested(self) -> None:
        for brackets in ("()", "[]"):
            with self.subTest(brackets=brackets):
                source = (
                    render(dict(texts_of(shipped())))
                    + "X = "
                    + brackets[0] * 5000
                    + brackets[1] * 5000
                    + "\n"
                )
                result = self.check(source)
                self.assertIn(result.code, (1, 2), result.text)
                self.assertNotIn("Traceback", result.text)

    def test_too_many_files(self) -> None:
        path = self.write(shipped())
        result = run("--enable", *([path] * (cun.MAX_FILES + 1)))
        self.assertEqual(result.code, 2, result.text)

    def test_very_long_string(self) -> None:
        self.assertError(self.check_table(changed("en", 1, "a" * 5000)), "length")

    def test_unreadable_file(self) -> None:
        if os.geteuid() == 0:
            self.skipTest("root reads everything")
        path = Path(self.write(shipped()))
        path.chmod(0)
        try:
            result = run("--enable", str(path))
        finally:
            path.chmod(0o644)
        self.assertEqual(result.code, 2, result.text)

    def test_findings_name_the_line(self) -> None:
        table = changed("pl", 1, "Zapisano snapshot.")
        result = self.check_table(table)
        line = [x for x in result.err.splitlines() if "jargon" in x][0]
        number = int(line.split(":")[1])
        self.assertIn("snapshot", render(table).splitlines()[number - 1])


class TestLibrary(Base):
    def test_placeholders_parser(self) -> None:
        p = cun.placeholders("{a} {0} {} %(n)s %d 50 % done")
        # "{0}" and "{}" are both field 0 to this reader.
        self.assertEqual(dict(p.fields), {"a": 1, "0": 2})
        self.assertEqual(dict(p.printf), {"(n)s": 1, "d": 1})
        self.assertEqual(p.broken, [])

    def test_jargon_helper(self) -> None:
        self.assertEqual(cun.jargon_in("Snapshots")[0], ["snapshot"])
        self.assertEqual(cun.jargon_in("corpus"), ([], []))


if __name__ == "__main__":
    unittest.main()
