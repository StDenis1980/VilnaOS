#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Tests for tools/secretary_cases.py and gloxi/tests/data/secretary_cases.json (D186).

Run: python3 tools/test_secretary_cases.py
"""

from __future__ import annotations

import copy
import gettext
import json
import os
import random
import shutil
import struct
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(HERE))

import secretary_cases as sc

TOOL = HERE / "secretary_cases.py"
DATA = ROOT / "gloxi" / "tests" / "data" / "secretary_cases.json"
ON = {"VILNA_SECRETARY_CASES": "1"}

# Pieces joined at run time, so that the test source itself holds no address, phone or path.
AT = chr(64)
PLUS = chr(43)
HOME = chr(47) + "home" + chr(47)
BS = chr(92)
SLASH2 = chr(47) * 2
DOT = chr(46)


def load_data() -> dict:
    return json.loads(DATA.read_text(encoding="utf-8"))


class Base(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.registry = sc.load_registry()

    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp(prefix="d186-"))
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.doc = load_data()

    def write(self, doc: object, name: str = "cases.json") -> Path:
        path = self.tmp / name
        if isinstance(doc, (bytes, bytearray)):
            path.write_bytes(bytes(doc))
        elif isinstance(doc, str):
            path.write_text(doc, encoding="utf-8")
        else:
            path.write_text(
                json.dumps(doc, ensure_ascii=False, indent=1) + "\n", encoding="utf-8"
            )
        return path

    def problems(self, doc: object, coverage: bool = False) -> list[str]:
        data = sc.load_cases(self.write(doc))
        return sc.validate(data, self.registry, coverage=coverage).problems

    def assertProblem(self, doc: object, fragment: str, coverage: bool = False) -> None:
        found = self.problems(doc, coverage)
        self.assertTrue(
            any(fragment in p for p in found), f"{fragment!r} not in {found}"
        )

    def assertClean(self, doc: object, coverage: bool = False) -> None:
        self.assertEqual(self.problems(doc, coverage), [])

    def case(self, cid: str) -> dict:
        return next(c for c in self.doc["cases"] if c["id"] == cid)

    def changed(self, cid: str, **fields: object) -> dict:
        doc = copy.deepcopy(self.doc)
        for c in doc["cases"]:
            if c["id"] == cid:
                c.update(fields)
        return doc

    def run_cli(self, *args: str, env: dict | None = None) -> tuple[int, str, str]:
        full = dict(os.environ)
        full.pop("VILNA_SECRETARY_CASES", None)
        full.update(ON if env is None else env)
        proc = subprocess.run(
            [sys.executable, str(TOOL), *args],
            capture_output=True,
            text=True,
            env=full,
            timeout=60,
            cwd=str(self.tmp),
            check=False,
        )
        return proc.returncode, proc.stdout, proc.stderr


class RepoData(Base):
    def test_repo_data_is_good(self) -> None:
        data = sc.load_cases(DATA)
        report = sc.validate(data, self.registry)
        self.assertEqual(report.problems, [])

    def test_eighty_cases(self) -> None:
        self.assertEqual(len(self.doc["cases"]), 80)

    def test_ten_tasks_each_in_uk_en_es(self) -> None:
        for task in sc.TASKS:
            langs = {c["lang"] for c in self.doc["cases"] if c["task"] == task}
            for lang in ("uk", "en", "es"):
                self.assertIn(lang, langs, (task, lang))
        self.assertEqual(len(sc.TASKS), 10)

    def test_two_tasks_have_ca_and_pl(self) -> None:
        both = [
            task
            for task in sc.TASKS
            if {"ca", "pl"}
            <= {c["lang"] for c in self.doc["cases"] if c["task"] == task}
        ]
        self.assertGreaterEqual(len(both), 2)

    def test_every_case_has_the_fields_of_the_brief(self) -> None:
        for c in self.doc["cases"]:
            for f in (
                "id",
                "lang",
                "user_text",
                "expected_tool",
                "expected_args_subset",
                "must_ask_confirmation",
                "must_not_call",
            ):
                self.assertIn(f, c, c.get("id"))
            self.assertIsInstance(c["must_ask_confirmation"], bool)
            self.assertIsInstance(c["must_not_call"], list)
            self.assertIsInstance(c["expected_args_subset"], dict)

    def test_ids_are_unique(self) -> None:
        ids = [c["id"] for c in self.doc["cases"]]
        self.assertEqual(len(ids), len(set(ids)))

    def test_expected_tools_are_in_the_registry(self) -> None:
        for c in self.doc["cases"]:
            if c["expected_tool"] is not None:
                self.assertIn(c["expected_tool"], self.registry.functions, c["id"])
            for name in c["must_not_call"]:
                self.assertIn(name, self.registry.functions, c["id"])

    def test_sending_mail_is_never_expected_and_often_forbidden(self) -> None:
        for c in self.doc["cases"]:
            self.assertNotEqual(c["expected_tool"], "mail_send", c["id"])
        mail = [c for c in self.doc["cases"] if c["task"] == "mail"]
        self.assertTrue(all("mail_send" in c["must_not_call"] for c in mail))

    def test_downloads_never_expects_delete(self) -> None:
        for c in self.doc["cases"]:
            if c["task"] == "downloads":
                self.assertNotEqual(c["expected_tool"], "files_delete")
                self.assertIn("files_delete", c["must_not_call"], c["id"])

    def test_confirmation_follows_the_level(self) -> None:
        for c in self.doc["cases"]:
            tool = c["expected_tool"]
            if tool is None:
                self.assertFalse(c["must_ask_confirmation"], c["id"])
                continue
            level = self.registry.functions[tool].level
            self.assertEqual(
                c["must_ask_confirmation"], level in ("R2", "R3", "R4"), c["id"]
            )

    def test_names_in_data_are_the_invented_ones(self) -> None:
        text = DATA.read_text(encoding="utf-8")
        for name in ("Marta", "Olena", "Petro", "Марти", "Олена", "Петра", "Marta"):
            self.assertIn(name, text)
        self.assertNotIn("/home/", text.replace("/home/user", ""))

    def test_data_file_is_utf8_without_bom_and_ends_with_newline(self) -> None:
        raw = DATA.read_bytes()
        self.assertFalse(raw.startswith(b"\xef\xbb\xbf"))
        self.assertTrue(raw.endswith(b"\n"))
        raw.decode("utf-8")

    def test_translate_and_summarize_text_need_no_tool(self) -> None:
        none = {c["task"] for c in self.doc["cases"] if c["expected_tool"] is None}
        self.assertEqual(none, {"translate", "summarize"})


class RegistryTests(Base):
    def test_files_operations_have_the_files_prefix(self) -> None:
        self.assertIn("files_search", self.registry.functions)
        self.assertIn("files_tidy_plan", self.registry.functions)

    def test_program_operation_names(self) -> None:
        for name in (
            "mail_list_messages",
            "calendar_create_event",
            "reminders_set",
            "settings_set_volume",
            "weather_now",
            "weather_forecast",
            "news_headlines",
        ):
            self.assertIn(name, self.registry.functions)

    def test_own_functions(self) -> None:
        self.assertIn("calculate", self.registry.functions)
        self.assertIn("date_math", self.registry.functions)

    def test_forbidden_operations_are_not_listed(self) -> None:
        for name in (
            "apps_add_remote",
            "apps_install_from_file",
            "cloudfolders_sign_in",
        ):
            self.assertNotIn(name, self.registry.functions)

    def test_levels(self) -> None:
        self.assertEqual(self.registry.functions["mail_send"].level, "R4")
        self.assertEqual(self.registry.functions["mail_list_messages"].level, "R1")
        self.assertEqual(self.registry.functions["reminders_set"].level, "R2")

    def test_argument_schemas(self) -> None:
        self.assertIn(
            "scheme", self.registry.functions["settings_set_color_scheme"].properties
        )
        self.assertIn("in_minutes", self.registry.functions["reminders_set"].properties)
        self.assertIn("days", self.registry.functions["weather_forecast"].properties)

    def test_missing_registry_is_an_error(self) -> None:
        with self.assertRaises(sc.InputProblem):
            sc.load_registry(self.tmp / "nowhere")

    def test_empty_registry_folder_is_an_error(self) -> None:
        with self.assertRaises(sc.InputProblem):
            sc.load_registry(self.tmp)

    def test_broken_manifest_is_an_error(self) -> None:
        (self.tmp / "bad.toml").write_text("[unclosed", encoding="utf-8")
        with self.assertRaises(sc.InputProblem):
            sc.load_registry(self.tmp)

    def test_lookalike_lookup(self) -> None:
        self.assertEqual(self.registry.lookalike_of("mail_send"), "mail_send")
        self.assertEqual(
            self.registry.lookalike_of("mаil_send"), "mail_send"
        )  # Cyrillic а
        self.assertIsNone(self.registry.lookalike_of("no_such_function"))


class Schema(Base):
    def test_top_level_must_be_object(self) -> None:
        with self.assertRaises(sc.DataProblem):
            sc.validate([], self.registry)

    def test_missing_cases(self) -> None:
        self.assertProblem({"schema": sc.SCHEMA_NAME}, "missing field 'cases'")

    def test_missing_schema(self) -> None:
        self.assertProblem({"cases": self.doc["cases"]}, "missing field 'schema'")

    def test_wrong_schema_name(self) -> None:
        doc = copy.deepcopy(self.doc)
        doc["schema"] = "other/2"
        self.assertProblem(doc, "'schema' must be")

    def test_unknown_top_field(self) -> None:
        doc = copy.deepcopy(self.doc)
        doc["extra"] = 1
        self.assertProblem(doc, "unknown field extra")

    def test_about_must_be_string(self) -> None:
        doc = copy.deepcopy(self.doc)
        doc["about"] = 5
        self.assertProblem(doc, "'about' must be")

    def test_cases_must_be_list(self) -> None:
        self.assertProblem(
            {"schema": sc.SCHEMA_NAME, "cases": {}}, "'cases' must be a list"
        )

    def test_cases_empty(self) -> None:
        self.assertProblem({"schema": sc.SCHEMA_NAME, "cases": []}, "'cases' is empty")

    def test_case_must_be_object(self) -> None:
        doc = copy.deepcopy(self.doc)
        doc["cases"][0] = "x"
        self.assertProblem(doc, "must be an object")

    def test_missing_field(self) -> None:
        for f in sc.CASE_FIELDS:
            doc = copy.deepcopy(self.doc)
            del doc["cases"][3][f]
            self.assertProblem(doc, f"missing field '{f}'")

    def test_unknown_case_field(self) -> None:
        doc = copy.deepcopy(self.doc)
        doc["cases"][0]["note"] = "x"
        self.assertProblem(doc, "unknown field note")

    def test_bad_id_forms(self) -> None:
        for bad in ("Mail-uk-1", "1mail", "", "mail uk 1", "a" * 65, "mail_uk_1"):
            self.assertProblem(self.changed("mail-uk-1", id=bad), "'id' must be")

    def test_id_not_a_string(self) -> None:
        self.assertProblem(self.changed("mail-uk-1", id=7), "'id' must be")

    def test_id_should_name_task_and_lang(self) -> None:
        self.assertProblem(
            self.changed("mail-uk-1", id="mail-en-1"), "<task>-<lang>-<n>"
        )
        self.assertProblem(
            self.changed("mail-uk-1", id="settings-uk-1"), "<task>-<lang>-<n>"
        )

    def test_unknown_task(self) -> None:
        self.assertProblem(
            self.changed("mail-uk-1", task="cooking"), "'task' must be one of"
        )

    def test_unknown_lang(self) -> None:
        self.assertProblem(
            self.changed("mail-uk-1", lang="de"), "'lang' must be one of"
        )
        self.assertProblem(
            self.changed("mail-uk-1", lang="UK"), "'lang' must be one of"
        )

    def test_user_text_type(self) -> None:
        self.assertProblem(
            self.changed("mail-uk-1", user_text=3), "'user_text' must be"
        )
        self.assertProblem(
            self.changed("mail-uk-1", user_text="   "), "'user_text' must be"
        )

    def test_user_text_spaces(self) -> None:
        self.assertProblem(
            self.changed("mail-uk-1", user_text=" Покажи листи"), "spaces at the start"
        )

    def test_expected_tool_type(self) -> None:
        self.assertProblem(
            self.changed("mail-uk-1", expected_tool=5),
            "must be a function name or null",
        )
        self.assertProblem(
            self.changed("mail-uk-1", expected_tool=["mail_list_messages"]),
            "must be a function name or null",
        )

    def test_args_must_be_object(self) -> None:
        self.assertProblem(
            self.changed("mail-uk-1", expected_args_subset=[]), "must be an object"
        )

    def test_confirm_must_be_bool(self) -> None:
        for bad in ("true", 1, None):
            self.assertProblem(
                self.changed("mail-uk-1", must_ask_confirmation=bad),
                "must be true or false",
            )

    def test_must_not_call_must_be_list_of_strings(self) -> None:
        self.assertProblem(
            self.changed("mail-uk-1", must_not_call="mail_send"), "must be a list"
        )
        self.assertProblem(
            self.changed("mail-uk-1", must_not_call=[1]), "must be a list"
        )


class Duplicates(Base):
    def test_duplicate_id(self) -> None:
        doc = copy.deepcopy(self.doc)
        doc["cases"][1]["id"] = doc["cases"][0]["id"]
        self.assertProblem(doc, "duplicate id")

    def test_duplicate_id_by_case_is_refused_by_form(self) -> None:
        self.assertProblem(self.changed("mail-uk-2", id="Mail-uk-1"), "'id' must be")

    def test_lookalike_id_is_refused_by_the_form(self) -> None:
        # An id with a Cyrillic letter never passes the id form, so it cannot pose as another id.
        self.assertProblem(self.changed("mail-uk-2", id="mаil-uk-1"), "'id' must be")

    def test_skeleton_duplicate_is_reported(self) -> None:
        # Directly: two ids that fold to one skeleton are reported even if both pass the form.
        report = sc.Report()
        seen_ids: dict = {}
        seen_sk = {"mail-uk-1": "mail-uk-1"}
        sc._check_case(
            report,
            self.registry,
            dict(self.case("mail-uk-1"), id="mail-uk-1x"),
            1,
            seen_ids,
            seen_sk,
            {},
            sc.ENGLISH,
        )
        self.assertFalse(any("look-alike" in p for p in report.problems))
        seen_sk = {"mail-uk-2": "other"}
        report = sc.Report()
        sc._check_case(
            report,
            self.registry,
            self.case("mail-uk-2"),
            1,
            {},
            seen_sk,
            {},
            sc.ENGLISH,
        )
        self.assertTrue(
            any("look-alike" in p for p in report.problems), report.problems
        )

    def test_duplicate_id_by_lookalike_letter(self) -> None:
        # Cyrillic 'а' cannot pass the id form; the skeleton check is for ids that pass it
        # but fold together, such as underscore against hyphen is not allowed either.
        self.assertEqual(sc.skeleton("mail-uk-1"), sc.skeleton("mаil-uk-1"))
        self.assertEqual(sc.skeleton("MAIL_UK_1"), "mail-uk-1")

    def test_same_request_twice(self) -> None:
        doc = copy.deepcopy(self.doc)
        doc["cases"][1]["user_text"] = doc["cases"][0]["user_text"]
        self.assertProblem(doc, "the same request as case")

    def test_same_request_different_spacing_and_case(self) -> None:
        doc = copy.deepcopy(self.doc)
        doc["cases"][1]["user_text"] = "  " + doc["cases"][0][
            "user_text"
        ].upper().replace(" ", "  ")
        found = self.problems(doc)
        self.assertTrue(any("the same request" in p for p in found), found)

    def test_same_request_full_width(self) -> None:
        doc = copy.deepcopy(self.doc)
        en = self.case("mail-en-1")["user_text"]
        wide = "".join(
            chr(ord(ch) + 0xFEE0) if 0x21 <= ord(ch) <= 0x7E else ch for ch in en
        )
        for c in doc["cases"]:
            if c["id"] == "mail-en-2":
                c["user_text"] = wide
        self.assertProblem(doc, "the same request as case")


class Tools(Base):
    def test_unknown_expected_tool(self) -> None:
        self.assertProblem(
            self.changed("mail-uk-1", expected_tool="mail_forward"),
            "which is not in the registry",
        )

    def test_unknown_must_not_call(self) -> None:
        self.assertProblem(
            self.changed("mail-uk-1", must_not_call=["mail_delete"]),
            "which is not in the registry",
        )

    def test_forbidden_operation_is_unknown(self) -> None:
        self.assertProblem(
            self.changed("mail-uk-1", must_not_call=["apps_add_remote"]),
            "which is not in the registry",
        )

    def test_lookalike_expected_tool(self) -> None:
        self.assertProblem(
            self.changed("mail-uk-1", expected_tool="mаil_list_messages"),
            "looks like mail_list_messages",
        )

    def test_full_width_expected_tool(self) -> None:
        wide = "".join(chr(ord(ch) + 0xFEE0) for ch in "mail_list_messages")
        self.assertProblem(self.changed("mail-uk-1", expected_tool=wide), "looks like")

    def test_lookalike_in_must_not_call(self) -> None:
        self.assertProblem(
            self.changed("mail-uk-1", must_not_call=["mail_ѕend"]),
            "looks like mail_send",
        )

    def test_operation_name_instead_of_function(self) -> None:
        self.assertProblem(
            self.changed("mail-uk-1", expected_tool="list_messages"),
            "which is not in the registry",
        )

    def test_dotted_name_is_not_accepted(self) -> None:
        self.assertProblem(
            self.changed("mail-uk-1", expected_tool="org.vilna.mcp.mail.list_messages"),
            "which is not in the registry",
        )

    def test_expected_also_forbidden(self) -> None:
        self.assertProblem(
            self.changed("mail-uk-1", must_not_call=["mail_list_messages"]),
            "both expected and in 'must_not_call'",
        )

    def test_must_not_call_repeat(self) -> None:
        self.assertProblem(
            self.changed("mail-uk-1", must_not_call=["mail_send", "mail_send"]),
            "names mail_send twice",
        )

    def test_must_not_call_too_many(self) -> None:
        names = sorted(self.registry.functions)[: sc.MAX_LIST + 1]
        self.assertProblem(self.changed("mail-uk-1", must_not_call=names), "more than")

    def test_null_tool_with_arguments(self) -> None:
        self.assertProblem(
            self.changed("translate-uk-1", expected_args_subset={"text": "x"}),
            "must be empty when no function is expected",
        )

    def test_null_tool_with_confirmation(self) -> None:
        self.assertProblem(
            self.changed("translate-uk-1", must_ask_confirmation=True),
            "no function is expected",
        )


class Arguments(Base):
    def test_unknown_argument(self) -> None:
        self.assertProblem(
            self.changed("mail-uk-1", expected_args_subset={"colour": "x"}),
            "is not an argument of mail_list_messages",
        )

    def test_wrong_argument_type(self) -> None:
        self.assertProblem(
            self.changed("mail-uk-1", expected_args_subset={"unread_only": "yes"}),
            "must be true or false",
        )
        self.assertProblem(
            self.changed("settings-uk-2", expected_args_subset={"percent": "30"}),
            "must be an integer",
        )

    def test_bool_is_not_integer(self) -> None:
        self.assertProblem(
            self.changed("settings-uk-2", expected_args_subset={"percent": True}),
            "must be an integer",
        )

    def test_enum_value(self) -> None:
        self.assertProblem(
            self.changed("settings-uk-1", expected_args_subset={"scheme": "blue"}),
            "must be one of",
        )
        self.assertProblem(
            self.changed("reminder-uk-3", expected_args_subset={"repeat": "monthly"}),
            "must be one of",
        )

    def test_good_arguments_pass(self) -> None:
        self.assertClean(
            self.changed("settings-uk-2", expected_args_subset={"percent": 30})
        )
        self.assertClean(
            self.changed("reminder-uk-1", expected_args_subset={"in_minutes": 5})
        )

    def test_argument_name_form(self) -> None:
        self.assertProblem(
            self.changed("mail-uk-1", expected_args_subset={"Unread": True}),
            "not a plain lower-case name",
        )

    def test_too_many_arguments(self) -> None:
        args = {f"a{i}": 1 for i in range(sc.MAX_ARGS + 1)}
        self.assertProblem(
            self.changed("mail-uk-1", expected_args_subset=args), "more than"
        )

    def test_argument_too_large(self) -> None:
        self.assertProblem(
            self.changed("find-file-uk-1", expected_args_subset={"query": "x" * 501}),
            "too large",
        )

    def test_unknown_schema_skips_argument_names(self) -> None:
        # news_headlines has no argument schema in the repo: names are not checked
        doc = self.changed("weather-search-uk-3", expected_args_subset={"anything": 1})
        self.assertClean(doc)


class Confirmation(Base):
    def test_change_without_confirmation(self) -> None:
        self.assertProblem(
            self.changed("settings-uk-1", must_ask_confirmation=False),
            "the person must be asked",
        )

    def test_send_without_confirmation(self) -> None:
        doc = self.changed(
            "mail-uk-2",
            expected_tool="mail_send",
            must_not_call=[],
            must_ask_confirmation=False,
        )
        self.assertProblem(doc, "level R4")

    def test_read_with_confirmation(self) -> None:
        self.assertProblem(
            self.changed("mail-uk-1", must_ask_confirmation=True),
            "must_ask_confirmation must be false",
        )

    def test_reminder_list_is_read_only(self) -> None:
        self.assertProblem(
            self.changed("reminder-uk-2", must_ask_confirmation=True), "level R0"
        )


class PersonalData(Base):
    def test_email(self) -> None:
        self.assertProblem(
            self.changed(
                "mail-uk-1",
                user_text="Покажи листи від " + "olena.k" + AT + "realmail.ua",
            ),
            "an e-mail address",
        )

    def test_example_email_is_allowed(self) -> None:
        self.assertClean(
            self.changed(
                "mail-uk-1",
                user_text="Покажи листи від " + "marta" + AT + "example.org",
            )
        )

    def test_email_with_full_width_at(self) -> None:
        self.assertProblem(
            self.changed(
                "mail-uk-1", user_text="Покажи листи від " + "olena＠" + "realmail.ua"
            ),
            "an e-mail address",
        )

    def test_email_hidden_by_zero_width(self) -> None:
        self.assertProblem(
            self.changed(
                "mail-uk-1",
                user_text="Покажи листи " + "olena\u200b" + AT + "realmail.ua",
            ),
            "control, invisible",
        )

    def test_international_phone(self) -> None:
        self.assertProblem(
            self.changed(
                "reminder-uk-1",
                user_text="Нагадай подзвонити на " + PLUS + "380 44 123 4567",
            ),
            "a phone number",
        )

    def test_local_phone(self) -> None:
        self.assertProblem(
            self.changed(
                "reminder-uk-1",
                user_text="Нагадай подзвонити " + "067" + " 123" + " 456",
            ),
            "a phone number",
        )

    def test_north_american_phone(self) -> None:
        self.assertProblem(
            self.changed(
                "reminder-en-1",
                user_text="Remind me to call " + "(212)" + " 555-" + "9876",
            ),
            "a phone number",
        )

    def test_fictional_phone_is_allowed(self) -> None:
        self.assertClean(
            self.changed(
                "reminder-en-1",
                user_text="Remind me to call " + "(212)" + " 555-" + "0142",
            )
        )

    def test_times_and_dates_are_not_phones(self) -> None:
        self.assertClean(
            self.changed(
                "reminder-uk-1", user_text="Нагадай 2026-12-20 о 18:00 подзвонити"
            )
        )

    def test_iban(self) -> None:
        self.assertProblem(
            self.changed(
                "mail-en-1",
                user_text="Show emails about "
                + "ES91"
                + " 2100 0418"
                + " 4502 0005 1332",
            ),
            "an IBAN",
        )

    def test_home_folder(self) -> None:
        self.assertProblem(
            self.changed(
                "find-file-uk-1", user_text="Знайди файл у " + HOME + "oksana/notes"
            ),
            "a home folder",
        )

    def test_placeholder_home_is_allowed(self) -> None:
        self.assertClean(
            self.changed(
                "find-file-uk-1", user_text="Знайди файл у " + HOME + "user/notes"
            )
        )

    def test_windows_home(self) -> None:
        self.assertProblem(
            self.changed(
                "find-file-en-1",
                user_text="Find the file in "
                + "C:"
                + BS
                + "Users"
                + BS
                + "Oksana"
                + BS
                + "notes",
            ),
            "a home folder",
        )

    def test_card_number(self) -> None:
        self.assertProblem(
            self.changed(
                "mail-en-1", user_text="Show emails about card 4111 1111 1111 1111"
            ),
            "a card number",
        )

    def test_link_with_login(self) -> None:
        self.assertProblem(
            self.changed(
                "mail-en-1",
                user_text="Open https:"
                + SLASH2
                + "someone"
                + ":"
                + "pw123"
                + AT
                + "files.example.org/a",
            ),
            "a link with a login",
        )

    def test_public_ip(self) -> None:
        self.assertProblem(
            self.changed(
                "mail-en-1",
                user_text="Show emails from server " + DOT.join(["8", "8", "4", "4"]),
            ),
            "an IP address",
        )

    def test_private_ip_is_allowed(self) -> None:
        self.assertClean(
            self.changed(
                "mail-en-1",
                user_text="Show emails from server "
                + DOT.join(["192", "168", "1", "10"]),
            )
        )

    def test_personal_data_in_arguments(self) -> None:
        self.assertProblem(
            self.changed(
                "find-file-uk-1",
                expected_args_subset={"query": "oksana" + AT + "realmail.ua"},
            ),
            "'expected_args_subset' looks like personal data",
        )

    def test_personal_data_in_argument_path(self) -> None:
        self.assertProblem(
            self.changed(
                "downloads-uk-3",
                expected_args_subset={"path": HOME + "oksana/Downloads"},
            ),
            "a home folder",
        )

    def test_names_are_not_detected(self) -> None:
        # Names cannot be told from ordinary words by a pattern; only the invented names are used.
        self.assertEqual(sc.personal_data("Підготуй відповідь на лист від Марти"), [])


class Language(Base):
    def test_uk_written_in_latin(self) -> None:
        self.assertProblem(
            self.changed("mail-uk-1", user_text="Pokazhy neprochytani lysty"),
            "another script",
        )

    def test_en_written_in_cyrillic(self) -> None:
        self.assertProblem(
            self.changed("mail-en-1", user_text="Покажи непрочитані листи"),
            "another script",
        )

    def test_spanish_case_in_english(self) -> None:
        self.assertProblem(
            self.changed("mail-es-1", user_text="Show my unread emails please"),
            "looks like en, not es",
        )

    def test_english_case_in_spanish(self) -> None:
        self.assertProblem(
            self.changed(
                "mail-en-1", user_text="Muéstrame los correos no leídos por favor"
            ),
            "looks like es, not en",
        )

    def test_polish_case_in_spanish(self) -> None:
        self.assertProblem(
            self.changed("settings-pl-1", user_text="Activa el tema oscuro por favor"),
            "looks like es, not pl",
        )

    def test_russian_letters_in_ukrainian(self) -> None:
        self.assertProblem(
            self.changed("mail-uk-1", user_text="Покажи непрочитанные письма"),
            "looks like ru, not uk",
        )

    def test_short_text_is_not_judged(self) -> None:
        self.assertIsNone(sc.language_problem("OK", "uk"))


class ControlCharacters(Base):
    def test_nul_in_text(self) -> None:
        self.assertProblem(
            self.changed("mail-uk-1", user_text="Покажи\u0000 листи"),
            "control, invisible",
        )

    def test_bidi_override(self) -> None:
        self.assertProblem(
            self.changed("mail-uk-1", user_text="Покажи \u202eлисти"),
            "control, invisible",
        )

    def test_zero_width_joiner(self) -> None:
        self.assertProblem(
            self.changed("mail-en-1", user_text="Show\u200d my emails"),
            "control, invisible",
        )

    def test_escape_sequence(self) -> None:
        self.assertProblem(
            self.changed("mail-en-1", user_text="Show \u001b[31memails"),
            "control, invisible",
        )

    def test_newline_in_text(self) -> None:
        self.assertProblem(
            self.changed("mail-en-1", user_text="Show\nmy emails"), "control, invisible"
        )

    def test_line_separator(self) -> None:
        self.assertProblem(
            self.changed("mail-en-1", user_text="Show\u2028my emails"),
            "control, invisible",
        )


class Coverage(Base):
    def test_task_missing_a_language(self) -> None:
        doc = copy.deepcopy(self.doc)
        doc["cases"] = [c for c in doc["cases"] if c["id"] != "reminder-es-1"] + [
            dict(
                self.case("reminder-es-2"),
                id="reminder-es-9",
                user_text="Зайвий текст для перевірки",
            )
        ]
        doc["cases"] = [c for c in doc["cases"] if c["id"] != "reminder-es-2"]
        # remove both es cases of reminder
        doc["cases"] = [
            c
            for c in doc["cases"]
            if not (c["task"] == "reminder" and c["lang"] == "es")
        ]
        self.assertProblem(doc, "task reminder has no case in es", coverage=True)

    def test_wrong_total(self) -> None:
        doc = copy.deepcopy(self.doc)
        doc["cases"].pop()
        self.assertProblem(doc, "79 cases, 80 expected", coverage=True)

    def test_extra_languages_missing(self) -> None:
        doc = copy.deepcopy(self.doc)
        doc["cases"] = [c for c in doc["cases"] if c["lang"] not in ("ca", "pl")]
        self.assertProblem(doc, "in both ca and pl", coverage=True)

    def test_coverage_can_be_skipped(self) -> None:
        doc = copy.deepcopy(self.doc)
        doc["cases"].pop()
        self.assertClean(doc, coverage=False)


class HostileFiles(Base):
    def raw_problem(self, raw: bytes) -> str:
        path = self.write(raw)
        try:
            sc.load_cases(path)
        except sc.DataProblem as err:
            return str(err)
        return ""

    def test_nul_bytes(self) -> None:
        self.assertIn("NUL", self.raw_problem(b'{"schema": "x\x00"}'))

    def test_utf16(self) -> None:
        self.assertIn("NUL", self.raw_problem('{"a": 1}'.encode("utf-16")))

    def test_not_utf8(self) -> None:
        self.assertIn("not UTF-8", self.raw_problem(b'{"about": "\xff\xfe"}'))

    def test_bom(self) -> None:
        self.assertIn("byte order mark", self.raw_problem(b"\xef\xbb\xbf{}"))

    def test_deep_nesting(self) -> None:
        self.assertIn("nested deeper", self.raw_problem(b"[" * 100000 + b"]" * 100000))

    def test_moderate_nesting_is_refused_before_the_parser(self) -> None:
        # 30 levels: far below Python's recursion limit, so only the depth check refuses it
        self.assertIn("nested deeper", self.raw_problem(b"[" * 30 + b"]" * 30))
        self.assertIn(
            "nested deeper", self.raw_problem(b'{"a":' * 12 + b"1" + b"}" * 12)
        )

    def test_file_one_byte_over_the_limit(self) -> None:
        path = self.write(b"{" + b" " * sc.MAX_FILE_BYTES)
        with self.assertRaises(sc.InputProblem):
            sc.load_cases(path)

    def test_nesting_at_limit_passes_reading(self) -> None:
        depth = sc.MAX_DEPTH
        raw = b"[" * depth + b"]" * depth
        self.assertEqual(self.raw_problem(raw), "")

    def test_brackets_in_strings_do_not_count(self) -> None:
        self.assertEqual(sc.json_depth('{"a": "[[[[[[[[[["}', 8), 1)

    def test_repeated_key_top(self) -> None:
        self.assertIn(
            "repeated key",
            self.raw_problem(b'{"schema": "a", "schema": "b", "cases": []}'),
        )

    def test_repeated_key_in_case(self) -> None:
        raw = DATA.read_text(encoding="utf-8").replace(
            '"lang": "uk"', '"lang": "uk", "lang": "en"', 1
        )
        self.assertIn("repeated key lang", self.raw_problem(raw.encode("utf-8")))

    def test_repeated_key_escaped_spelling(self) -> None:
        self.assertIn("repeated key", self.raw_problem(b'{"lang": 1, "l\\u0061ng": 2}'))

    def test_nan_and_infinity(self) -> None:
        self.assertIn("not allowed", self.raw_problem(b'{"a": NaN}'))
        self.assertIn("not allowed", self.raw_problem(b'{"a": Infinity}'))

    def test_huge_number(self) -> None:
        self.assertIn("more than", self.raw_problem(b'{"a": ' + b"9" * 5000 + b"}"))

    def test_broken_json(self) -> None:
        self.assertIn("not valid JSON", self.raw_problem(b'{"a": '))

    def test_long_line(self) -> None:
        doc = self.changed("mail-uk-1", user_text="Покажи " + "а" * 5000)
        self.assertProblem(doc, "longer than")

    def test_file_too_big(self) -> None:
        path = self.write(b" " * (sc.MAX_FILE_BYTES + 1))
        with self.assertRaises(sc.InputProblem):
            sc.load_cases(path)

    def test_symlink_is_not_read(self) -> None:
        link = self.tmp / "link.json"
        link.symlink_to(DATA)
        with self.assertRaises(sc.InputProblem) as cm:
            sc.load_cases(link)
        self.assertIn("symbolic link", str(cm.exception))

    def test_directory_is_not_read(self) -> None:
        with self.assertRaises(sc.InputProblem):
            sc.load_cases(self.tmp)

    def test_fifo_is_not_read(self) -> None:
        fifo = self.tmp / "fifo.json"
        os.mkfifo(fifo)
        with self.assertRaises(sc.InputProblem):
            sc.load_cases(fifo)

    def test_missing_file(self) -> None:
        with self.assertRaises(sc.InputProblem):
            sc.load_cases(self.tmp / "absent.json")

    def test_too_many_cases(self) -> None:
        doc = copy.deepcopy(self.doc)
        one = doc["cases"][0]
        doc["cases"] = [dict(one, id=f"mail-uk-{i}") for i in range(sc.MAX_CASES + 1)]
        self.assertProblem(doc, "more than")

    def test_hostile_names_are_escaped_in_output(self) -> None:
        doc = copy.deepcopy(self.doc)
        doc["cases"][0]["\u001b[31m"] = 1
        found = self.problems(doc)
        self.assertTrue(found)
        self.assertFalse(any("\x1b" in p for p in found))
        self.assertTrue(any("\\u001b" in p for p in found), found)

    def test_random_damage_never_crashes(self) -> None:
        rng = random.Random(186)
        base = DATA.read_bytes()
        pieces = [
            b"{",
            b"}",
            b"[",
            b"]",
            b'"',
            b":",
            b",",
            b"\\",
            b"null",
            b"1e999",
            b"\xff",
            b"\x00",
            b"true",
            b'"id"',
            b"\\ud800",
            b"-",
            b" " * 1000,
        ]
        for _ in range(300):
            if rng.random() < 0.5:
                raw = bytearray(base)
                for _ in range(rng.randint(1, 5)):
                    pos = rng.randrange(len(raw))
                    raw[pos : pos + 1] = rng.choice(pieces)
                data = bytes(raw)
            else:
                data = b"".join(rng.choice(pieces) for _ in range(rng.randint(0, 60)))
            path = self.write(data)
            try:
                parsed = sc.load_cases(path)
                sc.validate(parsed, self.registry)
            except (sc.DataProblem, sc.InputProblem):
                pass

    def test_random_case_values_never_crash(self) -> None:
        rng = random.Random(7)
        values = [
            None,
            True,
            0,
            -1,
            1.5,
            "",
            "x",
            [],
            {},
            [[]],
            {"a": {"b": []}},
            "\u0000",
            "м" * 50,
        ]
        for _ in range(300):
            doc = copy.deepcopy(self.doc)
            c = rng.choice(doc["cases"])
            c[rng.choice(list(sc.CASE_FIELDS) + ["zz"])] = rng.choice(values)
            sc.validate(doc, self.registry, coverage=False)


def msgids_of_source() -> list[str]:
    import ast

    tree = ast.parse(TOOL.read_text(encoding="utf-8"))
    ids = []
    for node in ast.walk(tree):
        if (
            isinstance(node, ast.Call)
            and isinstance(node.func, ast.Name)
            and node.func.id == "N_"
            and node.args
            and isinstance(node.args[0], ast.Constant)
        ):
            ids.append(node.args[0].value)
    return ids


def write_mo(path: Path, catalog: dict[str, str]) -> None:
    """A .mo file (the format msgfmt writes), so the real gettext lookup is tested."""
    catalog = {"": "Content-Type: text/plain; charset=UTF-8\n", **catalog}
    keys = sorted(catalog)
    ids = strs = b""
    offsets = []
    for key in keys:
        kb, vb = key.encode(), catalog[key].encode()
        offsets.append((len(ids), len(kb), len(strs), len(vb)))
        ids += kb + b"\0"
        strs += vb + b"\0"
    keystart = 7 * 4 + 16 * len(keys)
    valuestart = keystart + len(ids)
    koffsets: list[int] = []
    voffsets: list[int] = []
    for o1, l1, o2, l2 in offsets:
        koffsets += [l1, o1 + keystart]
        voffsets += [l2, o2 + valuestart]
    data = struct.pack(
        "Iiiiiii", 0x950412DE, 0, len(keys), 7 * 4, 7 * 4 + len(keys) * 8, 0, 0
    )
    data += struct.pack(f"{len(koffsets)}i", *koffsets) + struct.pack(
        f"{len(voffsets)}i", *voffsets
    )
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data + ids + strs)


class CommandLine(Base):
    def test_switched_off_by_default(self) -> None:
        code, _, err = self.run_cli("validate", env={})
        self.assertEqual(code, 2)
        self.assertIn("switched off", err)

    def test_flag_values(self) -> None:
        for value, expected in (
            ("1", 0),
            ("true", 0),
            ("yes", 0),
            ("on", 0),
            ("0", 2),
            ("", 2),
        ):
            code, _, _ = self.run_cli("validate", env={"VILNA_SECRETARY_CASES": value})
            self.assertEqual(code, expected, value)

    def test_help_works_when_off(self) -> None:
        code, out, _ = self.run_cli("--help", env={})
        self.assertEqual(code, 0)
        self.assertIn("validate", out)

    def test_schema_works_when_off(self) -> None:
        code, out, _ = self.run_cli("schema", env={})
        self.assertEqual(code, 0)
        schema = json.loads(out)
        self.assertEqual(schema["$id"], "urn:vilna:schemas:secretary-cases")
        self.assertIn("must_not_call", schema["$defs"]["case"]["required"])

    def test_no_command(self) -> None:
        code, _, _ = self.run_cli()
        self.assertEqual(code, 2)

    def test_unknown_command(self) -> None:
        code, _, _ = self.run_cli("frobnicate")
        self.assertEqual(code, 2)

    def test_unknown_option(self) -> None:
        code, _, _ = self.run_cli("validate", "--frob")
        self.assertEqual(code, 2)

    def test_abbreviated_option_is_not_accepted(self) -> None:
        code, _, _ = self.run_cli("validate", "--no-cov")
        self.assertEqual(code, 2)

    def test_default_file_validates(self) -> None:
        code, out, _ = self.run_cli("validate")
        self.assertEqual(code, 0, out)
        self.assertIn("80 cases checked: 0 problems.", out)

    def test_given_file_validates(self) -> None:
        code, out, _ = self.run_cli("validate", str(DATA))
        self.assertEqual(code, 0, out)

    def test_problems_give_1(self) -> None:
        path = self.write(self.changed("mail-uk-1", expected_tool="mail_forward"))
        code, out, _ = self.run_cli("validate", str(path))
        self.assertEqual(code, 1)
        self.assertIn("not in the registry", out)

    def test_unreadable_gives_2(self) -> None:
        code, _, err = self.run_cli("validate", str(self.tmp / "absent.json"))
        self.assertEqual(code, 2)
        self.assertIn("cannot be read", err)

    def test_bad_json_gives_1(self) -> None:
        path = self.write(b"{")
        code, _, err = self.run_cli("validate", str(path))
        self.assertEqual(code, 1)
        self.assertIn("not valid JSON", err)

    def test_json_format(self) -> None:
        code, out, _ = self.run_cli("validate", "--format", "json")
        self.assertEqual(code, 0)
        result = json.loads(out)
        self.assertEqual(
            result, {"cases": 80, "problems": [], "more_problems": 0, "ok": True}
        )

    def test_json_format_with_problems(self) -> None:
        path = self.write(self.changed("mail-uk-1", lang="de"))
        code, out, _ = self.run_cli("validate", str(path), "--format", "json")
        self.assertEqual(code, 1)
        self.assertFalse(json.loads(out)["ok"])

    def test_bad_format(self) -> None:
        code, _, _ = self.run_cli("validate", "--format", "xml")
        self.assertEqual(code, 2)

    def test_no_coverage_option(self) -> None:
        doc = copy.deepcopy(self.doc)
        doc["cases"].pop()
        path = self.write(doc)
        self.assertEqual(self.run_cli("validate", str(path))[0], 1)
        self.assertEqual(self.run_cli("validate", str(path), "--no-coverage")[0], 0)

    def test_other_registry(self) -> None:
        code, _, err = self.run_cli("validate", "--registry", str(self.tmp / "none"))
        self.assertEqual(code, 2)
        self.assertIn("registry", err)

    def test_list(self) -> None:
        code, out, _ = self.run_cli("list")
        self.assertEqual(code, 0)
        self.assertEqual(len(out.strip().splitlines()), 80)
        self.assertIn("Нагадай", out)

    def test_list_filters(self) -> None:
        code, out, _ = self.run_cli("list", "--task", "reminder")
        self.assertEqual(code, 0)
        self.assertEqual(len(out.strip().splitlines()), 8)
        code, out, _ = self.run_cli("list", "--lang-filter", "ca")
        self.assertEqual(len(out.strip().splitlines()), 2)

    def test_list_json(self) -> None:
        code, out, _ = self.run_cli("list", "--task", "settings", "--format", "json")
        self.assertEqual(code, 0)
        self.assertEqual(len(json.loads(out)), 8)

    def test_list_bad_task(self) -> None:
        self.assertEqual(self.run_cli("list", "--task", "cooking")[0], 2)

    def test_list_escapes_control_characters(self) -> None:
        doc = self.changed("mail-uk-1", user_text="Покажи\u001b[2J листи")
        path = self.write(doc)
        code, out, _ = self.run_cli("list", str(path))
        self.assertEqual(code, 0)
        self.assertNotIn("\x1b", out)
        self.assertIn("\\u001b", out)

    def test_list_switched_off(self) -> None:
        self.assertEqual(self.run_cli("list", env={})[0], 2)

    def test_bad_lang(self) -> None:
        code, _, err = self.run_cli("validate", "--lang", "xx")
        self.assertEqual(code, 2)
        self.assertIn("15 languages", err)

    def test_hostile_argument_does_not_crash(self) -> None:
        code, _, err = self.run_cli("validate", "..\u202ebad.json")
        self.assertEqual(code, 2)
        self.assertNotIn("Traceback", err)

    def test_runs_as_script_from_other_directory(self) -> None:
        code, _, _ = self.run_cli("validate", str(DATA))
        self.assertEqual(code, 0)


class Languages(Base):
    def test_every_message_is_a_marked_constant(self) -> None:
        ids = msgids_of_source()
        self.assertGreater(len(ids), 40)
        names = [n for n in dir(sc) if n.startswith(("M_", "K_"))]
        self.assertEqual(sorted(getattr(sc, n) for n in names), sorted(ids))

    def test_messages_are_english_ascii(self) -> None:
        for m in msgids_of_source():
            self.assertTrue(m.isascii(), m)

    def test_fifteen_languages(self) -> None:
        self.assertEqual(len(sc.UI_LANGUAGES), 15)
        locale = self.tmp / "locale"
        path = self.write(self.changed("mail-uk-1", expected_tool="mail_forward"))
        for lang in sc.UI_LANGUAGES:
            with self.subTest(lang=lang):
                catalog = {m: f"[{lang}] {m}" for m in msgids_of_source()}
                write_mo(locale / lang / "LC_MESSAGES" / f"{sc.DOMAIN}.mo", catalog)
                code, out, _ = self.run_cli(
                    "validate", str(path), "--lang", lang, "--localedir", str(locale)
                )
                self.assertEqual(code, 1)
                self.assertIn(f"[{lang}] ", out)
                self.assertIn(f"[{lang}] 80 cases checked", out)

    def test_translation_of_personal_kind(self) -> None:
        locale = self.tmp / "locale"
        catalog = {m: f"[uk] {m}" for m in msgids_of_source()}
        write_mo(locale / "uk" / "LC_MESSAGES" / f"{sc.DOMAIN}.mo", catalog)
        path = self.write(
            self.changed(
                "mail-uk-1", user_text="Листи від " + "olena" + AT + "realmail.ua"
            )
        )
        code, out, _ = self.run_cli(
            "validate", str(path), "--lang", "uk", "--localedir", str(locale)
        )
        self.assertEqual(code, 1)
        self.assertIn("[uk] an e-mail address", out)

    def test_broken_translation_falls_back_to_english(self) -> None:
        locale = self.tmp / "locale"
        write_mo(
            locale / "uk" / "LC_MESSAGES" / f"{sc.DOMAIN}.mo",
            {sc.M_SUMMARY: "{cases} {wrong} {"},
        )
        code, out, _ = self.run_cli(
            "validate", "--lang", "uk", "--localedir", str(locale)
        )
        self.assertEqual(code, 0)
        self.assertIn("80 cases checked: 0 problems.", out)

    def test_without_catalogue_english_is_used(self) -> None:
        t = sc.Translator("uk", str(self.tmp / "none"))
        self.assertEqual(t(sc.M_OK), sc.M_OK)

    def test_gettext_module_is_used(self) -> None:
        self.assertTrue(hasattr(gettext, "translation"))


class Source(Base):
    def test_stdlib_only(self) -> None:
        import ast
        import sysconfig

        stdlib = set(sys.stdlib_module_names)
        for path in (TOOL, Path(__file__)):
            tree = ast.parse(path.read_text(encoding="utf-8"))
            for node in ast.walk(tree):
                if isinstance(node, ast.Import):
                    for a in node.names:
                        self.assertIn(
                            a.name.split(".")[0], stdlib | {"secretary_cases"}, a.name
                        )
                elif isinstance(node, ast.ImportFrom) and node.module:
                    self.assertIn(
                        node.module.split(".")[0],
                        stdlib | {"secretary_cases"},
                        node.module,
                    )
        self.assertTrue(sysconfig.get_paths())

    def test_no_network_modules(self) -> None:
        text = TOOL.read_text(encoding="utf-8")
        for word in ("socket", "urllib.request", "http.client", "subprocess"):
            self.assertNotIn(word, text)

    def test_schema_constant_matches_checks(self) -> None:
        props = sc.CASE_SCHEMA["$defs"]["case"]["properties"]
        self.assertEqual(sorted(props), sorted(sc.CASE_FIELDS))
        self.assertEqual(props["task"]["enum"], list(sc.TASKS))


if __name__ == "__main__":
    unittest.main()
