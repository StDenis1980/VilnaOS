#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Tests for tools/check_agent_profiles.py on small fake catalogues and on the real repo.

Run: python3 tools/test_check_agent_profiles.py   (or pytest tools/test_check_agent_profiles.py)
"""

from __future__ import annotations

import contextlib
import io
import json
import os
import sys
import tempfile
import unicodedata
import unittest
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))

import check_agent_profiles as cap  # after sys.path.insert above

LANGS = ("uk", "en", "es", "pl", "de", "fr", "it", "ro", "cs", "lt", "ca", "ca@valencia", "gl",
         "eu", "pt")  # fmt: skip

# "Read the notes of Ostrivka library" in 15 languages: made-up summaries of a made-up program.
SUMMARIES = {
    "uk": "Прочитати нотатки бібліотеки Острівки",
    "en": "Read the notes of the Ostrivka library",
    "es": "Leer las notas de la biblioteca de Ostrivka",
    "pl": "Przeczytaj notatki biblioteki w Ostrivce",
    "de": "Die Notizen der Bibliothek Ostrivka lesen",
    "fr": "Lire les notes de la bibliothèque d'Ostrivka",
    "it": "Leggere le note della biblioteca di Ostrivka",
    "ro": "Citește notițele bibliotecii din Ostrivka",
    "cs": "Přečíst poznámky knihovny v Ostrivce",
    "lt": "Perskaityti Ostrivkos bibliotekos užrašus",
    "ca": "Llegir les notes de la biblioteca d'Ostrivka",
    "ca@valencia": "Llegir les notes de la biblioteca d'Ostrivka (valencià)",
    "gl": "Ler as notas da biblioteca de Ostrivka",
    "eu": "Ostrivkako liburutegiaren oharrak irakurri",
    "pt": "Ler as notas da biblioteca de Ostrivka (português)",
}

BUILTIN = "sandro/src/sandro/manifests/"
CATALOGUE = "sandro/catalogue/"

BASE_PROFILES = """\
version = 1
[observer]
tools = ["org.example.notes"]
include = []
exclude = []
[personal]
yes = ["org.example.notes.*"]
maybe = []
"""

NOTES = """\
tool = "org.example.notes"
description = "Notes"
[launch]
module = "vilna_mcp_notes"
[operations.read]
level = "R1"
summary = "Read a note"
returns_external = true
[operations.status]
level = "R0"
summary = "See the state of the notes"
[operations.write]
level = "R2"
summary = "Change a note"
undoable = true
"""

SERVER = """\
READ = {"readOnlyHint": True}
TOOLS = [
    {"name": "read", "description": "Read a note", "inputSchema": {"type": "object"},
     "annotations": READ},
    {"name": "status", "description": "State", "inputSchema": {"type": "object"},
     "annotations": {"readOnlyHint": True}},
    {"name": "write", "description": "Write", "inputSchema": {"type": "object"},
     "annotations": {"readOnlyHint": False}},
]
"""


class Fake:
    """A throw-away repo folder with manifests, a server and the profiles."""

    def __init__(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.files: list[str] = []
        self.put(BUILTIN + "org.example.notes.toml", NOTES)
        self.put("mcp/notes/src/vilna_mcp_notes/__init__.py", "")
        self.put("mcp/notes/src/vilna_mcp_notes/server.py", SERVER)

    def put(self, rel: str, text: str | bytes) -> Path:
        path = self.root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        if isinstance(text, bytes):
            path.write_bytes(text)
        else:
            path.write_text(text, encoding="utf-8")
        if rel not in self.files:
            self.files.append(rel)
        return path

    def run(self, profiles: str) -> tuple[list[cap.Row], list[cap.Problem]]:
        prof, problems = cap.parse_profiles(profiles)
        rows, found = cap.collect(self.root, sorted(self.files), prof)
        return rows, problems + found

    def close(self) -> None:
        self.tmp.cleanup()


def errors(problems: list[cap.Problem]) -> list[str]:
    return [p.message for p in problems if not p.warning]


def warnings(problems: list[cap.Problem]) -> list[str]:
    return [p.message for p in problems if p.warning]


def row(rows: list[cap.Row], name: str) -> cap.Row:
    return next(r for r in rows if r.name == name)


class FakeCatalogue(unittest.TestCase):
    def setUp(self) -> None:
        self.fake = Fake()
        self.addCleanup(self.fake.close)

    def test_observer_reads_need_masking(self):
        rows, problems = self.fake.run(BASE_PROFILES)
        self.assertTrue(row(rows, "org.example.notes.read").observer)
        self.assertTrue(row(rows, "org.example.notes.status").observer)
        self.assertFalse(row(rows, "org.example.notes.write").observer)  # R2
        self.assertTrue(any("no [[masking]]" in e and "notes.read" in e for e in errors(problems)))

    def test_pending_masking_is_a_warning_and_the_gateway_is_fine(self):
        extra = '[[masking]]\noperation = "org.example.notes.%s"\nhow = "%s"\n'
        text = BASE_PROFILES + extra % ("read", "pending") + extra % ("status", "pending")
        _rows, problems = self.fake.run(text)
        self.assertEqual(errors(problems), [])
        self.assertEqual(sum("pending" in w for w in warnings(problems)), 2)
        text = (
            BASE_PROFILES
            + extra % ("read", "privacy-gateway")
            + extra % ("status", "privacy-gateway")
        )
        _rows, problems = self.fake.run(text)
        self.assertEqual(errors(problems) + warnings(problems), [])

    def test_a_write_at_r1_in_the_observer_profile_fails(self):
        self.fake.put(
            BUILTIN + "org.example.notes.toml",
            NOTES
            + ('[operations.tidy]\nlevel = "R1"\nsummary = "Tidy the notes"\nundoable = true\n'),
        )
        rows, problems = self.fake.run(BASE_PROFILES)
        self.assertEqual(row(rows, "org.example.notes.tidy").writes, "yes")
        self.assertTrue(
            any("changes something" in e and "notes.tidy" in e for e in errors(problems))
        )

    def test_the_words_of_a_name_count_when_there_is_no_hint(self):
        self.fake.put(
            BUILTIN + "org.example.notes.toml",
            NOTES + ('[operations.set_colour]\nlevel = "R1"\nsummary = "Colour"\n'),
        )
        rows, problems = self.fake.run(BASE_PROFILES)
        self.assertEqual(row(rows, "org.example.notes.set_colour").writes, "yes")
        self.assertTrue(any("notes.set_colour" in e for e in errors(problems)))

    def test_server_hints_are_read_with_ast(self):
        rows, _problems = self.fake.run(BASE_PROFILES)
        self.assertEqual(row(rows, "org.example.notes.read").why, ["server: readOnlyHint"])
        self.assertEqual(row(rows, "org.example.notes.write").writes, "yes")

    def test_read_only_hint_beats_a_word(self):
        self.fake.put(
            BUILTIN + "org.example.notes.toml",
            NOTES + ('[operations.run_check]\nlevel = "R1"\nsummary = "Run a check"\n'),
        )
        self.fake.put(
            "mcp/notes/src/vilna_mcp_notes/server.py",
            SERVER.replace(
                "]\n",
                '    {"name": "run_check", "inputSchema": {"type": "object"},'
                ' "annotations": READ},\n]\n',
            ),
        )
        rows, _problems = self.fake.run(BASE_PROFILES)
        self.assertEqual(row(rows, "org.example.notes.run_check").writes, "no")

    def test_the_server_is_never_imported(self):
        self.fake.put(
            "mcp/notes/src/vilna_mcp_notes/server.py", "raise SystemExit('imported!')\n" + SERVER
        )
        rows, _problems = self.fake.run(BASE_PROFILES)
        self.assertEqual(len(rows), 3)

    def test_unknown_effect_in_the_observer_profile_is_a_warning(self):
        self.fake.put(
            BUILTIN + "org.example.notes.toml",
            NOTES + ('[operations.ponder]\nlevel = "R0"\nsummary = "Ponder"\n'),
        )
        rows, problems = self.fake.run(BASE_PROFILES)
        self.assertEqual(row(rows, "org.example.notes.ponder").writes, "unknown")
        self.assertTrue(any("cannot tell" in w for w in warnings(problems)))

    def test_forbidden_actions_must_be_marked(self):
        self.fake.put(
            BUILTIN + "org.example.mail.toml",
            (
                'tool = "org.example.mail"\n[operations.send]\nlevel = "R4"\nsummary = "Send"\n'
                'egress = true\n[operations.read_password]\nlevel = "R1"\nsummary = "Read"\n'
            ),
        )
        self.fake.put(
            BUILTIN + "org.vilna.mcp.system.toml",
            (
                'tool = "org.vilna.mcp.system"\n[operations.rollback]\nlevel = "R4"\n'
                'summary = "Go back"\nundoable = true\n[operations.list_snapshots]\nlevel = "R0"\n'
                'summary = "See"\n'
            ),
        )
        self.fake.put(
            BUILTIN + "org.vilna.mcp.atspi.toml",
            (
                'tool = "org.vilna.mcp.atspi"\n[operations.activate]\nlevel = "R2"\n'
                'summary = "Press a button"\n[operations.read_window]\nlevel = "R1"\n'
                'summary = "Read a window"\nreturns_external = true\n'
            ),
        )
        self.fake.put(
            BUILTIN + "org.vilna.mcp.vpn.toml",
            (
                'tool = "org.vilna.mcp.vpn"\n[operations.killswitch_off]\nlevel = "R3"\n'
                'summary = "Turn the kill switch off"\n[operations.status]\nlevel = "R0"\n'
                'summary = "See"\n'
            ),
        )
        rows, problems = self.fake.run(BASE_PROFILES)
        rules = {r.name: r.forbidden_rule for r in rows if r.forbidden_rule}
        self.assertEqual(
            rules,
            {
                "org.example.mail.send": "send-mail",
                "org.example.mail.read_password": "passwords",
                "org.vilna.mcp.system.rollback": "system-rollback",
                "org.vilna.mcp.atspi.activate": "other-windows",
                "org.vilna.mcp.vpn.killswitch_off": "vpn",
            },
        )
        self.assertEqual(sum("not marked" in e for e in errors(problems)), 5)
        marks = "".join(
            f'[[forbidden]]\noperation = "{n}"\nrule = "{r}"\n' for n, r in rules.items()
        )
        _rows, problems = self.fake.run(BASE_PROFILES + marks)
        self.assertFalse(any("not marked" in e for e in errors(problems)))

    def test_an_exception_is_a_decision_for_one_tool(self):
        self.fake.put(
            BUILTIN + "org.example.mail.toml",
            ('tool = "org.example.mail"\n[operations.send]\nlevel = "R4"\nsummary = "Send"\n'),
        )
        text = BASE_PROFILES + (
            '[[exception]]\noperation = "org.example.mail.send"\n'
            'decision = "Denys, made-up date 2031-02-30"\n'
        )
        rows, problems = self.fake.run(text)
        self.assertFalse(any("not marked" in e for e in errors(problems)))
        self.assertTrue(row(rows, "org.example.mail.send").exception)

    def test_a_marked_forbidden_operation_cannot_be_in_the_observer_profile(self):
        text = (
            BASE_PROFILES + '[[forbidden]]\noperation = "org.example.notes.status"\n'
            'rule = "sandro"\n'
        )
        _rows, problems = self.fake.run(text)
        self.assertTrue(any("marked forbidden" in e for e in errors(problems)))

    def test_include_and_exclude(self):
        text = BASE_PROFILES.replace('tools = ["org.example.notes"]', "tools = []").replace(
            "include = []", 'include = ["org.example.notes.status"]'
        )
        rows, _problems = self.fake.run(text)
        self.assertEqual([r.name for r in rows if r.observer], ["org.example.notes.status"])
        text = BASE_PROFILES.replace("exclude = []", 'exclude = ["org.example.notes.read"]')
        rows, _problems = self.fake.run(text)
        self.assertEqual([r.name for r in rows if r.observer], ["org.example.notes.status"])

    def test_personal(self):
        rows, _problems = self.fake.run(
            BASE_PROFILES.replace('yes = ["org.example.notes.*"]', "yes = []").replace(
                "maybe = []", 'maybe = ["org.example.notes.read"]'
            )
        )
        self.assertEqual(row(rows, "org.example.notes.read").personal, "maybe")
        self.assertEqual(row(rows, "org.example.notes.status").personal, "no")

    def test_stale_entries_are_warnings(self):
        text = BASE_PROFILES + '[[forbidden]]\noperation = "org.example.gone.op"\nrule = "vpn"\n'
        _rows, problems = self.fake.run(text.replace("include = []", 'include = ["x.*"]'))
        stale = warnings(problems)
        self.assertTrue(any("no manifest has" in w for w in stale))
        self.assertTrue(any("matches no operation" in w for w in stale))


class Languages(unittest.TestCase):
    """A catalogue program whose summaries are in 15 languages, with hostile characters."""

    def setUp(self) -> None:
        self.fake = Fake()
        self.addCleanup(self.fake.close)
        parts = ['tool = "io.example.library"\n']
        for lang, text in SUMMARIES.items():
            key = lang.replace("@", "_")
            hostile = text + " |\x1b[2J\u202e<b>"
            parts.append(
                f'[operations.read_{key}]\nlevel = "R1"\n'
                f"summary = {json.dumps(hostile, ensure_ascii=True)}\n"
                "returns_external = true\n"
            )
            parts.append(
                f'[operations.delete_{key}]\nlevel = "R1"\n'
                f"summary = {json.dumps(text, ensure_ascii=True)}\n"
            )
        self.fake.put(CATALOGUE + "io.example.library.toml", "".join(parts))
        self.profiles = BASE_PROFILES.replace(
            'tools = ["org.example.notes"]', 'tools = ["io.example.library"]'
        )

    def test_fifteen_languages(self):
        self.assertEqual(tuple(SUMMARIES), LANGS)

    def test_effect_does_not_depend_on_the_language(self):
        rows, problems = self.fake.run(self.profiles)
        for lang in LANGS:
            key = lang.replace("@", "_")
            self.assertEqual(row(rows, f"io.example.library.read_{key}").writes, "no", lang)
            self.assertEqual(row(rows, f"io.example.library.delete_{key}").writes, "yes", lang)
        self.assertEqual(sum("changes something" in e for e in errors(problems)), 15)
        self.assertEqual(sum("no [[masking]]" in e for e in errors(problems)), 15)

    def test_markdown_and_json_are_safe(self):
        rows, problems = self.fake.run(self.profiles)
        md = cap.render_markdown(rows)
        for bad in ("\x1b", "\u202e", "<b>"):
            self.assertNotIn(bad, md)
        for line in md.splitlines():
            if line.startswith("| io.example.library"):
                self.assertEqual(line.count("|") - line.count("\\u007c"), 10, line)
        data = json.loads(cap.render_json(rows, problems))
        self.assertEqual(len(data["operations"]), 33)  # 30 here and 3 of the notes
        for p in problems:
            self.assertFalse(any(unicodedata.category(c) == "Cc" for c in str(p)))


class Hostile(unittest.TestCase):
    def setUp(self) -> None:
        self.fake = Fake()
        self.addCleanup(self.fake.close)

    def test_broken_manifests_are_skipped_with_a_warning(self):
        self.fake.put(CATALOGUE + "binary.toml", b"\x00\xff\xfe" * 100)
        self.fake.put(CATALOGUE + "huge.toml", "# " + "x" * (70 * 1024) + "\n")
        self.fake.put(CATALOGUE + "bad.toml", "tool = [\n")
        self.fake.put(CATALOGUE + "noops.toml", 'tool = "x"\noperations = 3\n')
        self.fake.put(
            CATALOGUE + "ops.toml",
            ('tool = "io.example.ops"\n[operations]\nplain = 1\n[operations.odd]\nlevel = "R9"\n'),
        )
        self.fake.put(
            CATALOGUE + "dup.toml", 'tool = "org.example.notes"\n[operations.x]\nlevel = "R0"\n'
        )
        target = self.fake.root / CATALOGUE / "link.toml"
        os.symlink("/etc/hostname", target)
        self.fake.files.append(CATALOGUE + "link.toml")
        rows, problems = self.fake.run(BASE_PROFILES)
        self.assertEqual({r.tool for r in rows}, {"org.example.notes"})
        self.assertGreaterEqual(len(warnings(problems)), 7)

    def test_a_huge_server_package_is_not_read(self):
        for i in range(cap.MAX_SERVER_FILES + 1):
            self.fake.put(f"mcp/notes/src/vilna_mcp_notes/extra{i:04d}.py", "X = 1\n")
        rows, problems = self.fake.run(BASE_PROFILES)
        self.assertTrue(any("hints not read" in w for w in warnings(problems)))
        self.assertNotIn("server: readOnlyHint", row(rows, "org.example.notes.read").why)

    def test_broken_profiles_are_errors(self):
        for text, expected in (
            ("version = [", "not valid TOML"),
            ("shell = 'rm'\n" + BASE_PROFILES, "unknown key"),
            (BASE_PROFILES.replace("version = 1", "version = 2"), "version must be 1"),
            (BASE_PROFILES + '[[masking]]\noperation = "a.b"\nhow = "trust me"\n', "how must"),
            (BASE_PROFILES + '[[forbidden]]\noperation = "a.b"\nrule = "nope"\n', "unknown rule"),
            (BASE_PROFILES + '[[forbidden]]\noperation = "a.b"\n', "needs exactly"),
            (BASE_PROFILES.replace('tools = ["org.example.notes"]', "tools = 3"), "list of"),
        ):
            _prof, problems = cap.parse_profiles(text)
            self.assertTrue(any(expected in e for e in errors(problems)), (text[-60:], problems))

    def test_profiles_file_problems(self):
        with tempfile.TemporaryDirectory() as tmp:
            missing = Path(tmp, "nope.toml")
            _p, problems = cap.read_profiles(missing, "nope.toml")
            self.assertIn("missing", errors(problems)[0])
            bad = Path(tmp, "bad.toml")
            bad.write_bytes(b"\xff\xfe")
            _p, problems = cap.read_profiles(bad, "bad.toml")
            self.assertIn("not UTF-8", errors(problems)[0])

    def test_clean(self):
        self.assertEqual(cap.clean("a\x00|b"), "a\\u0000\\u007cb")
        self.assertEqual(cap.clean("Острівка"), "Острівка")
        self.assertEqual(len(cap.clean("x" * 500)), 200)


def run_main(*args: str) -> tuple[int, str, str]:
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        code = cap.main(list(args))
    return code, out.getvalue(), err.getvalue()


class RealRepo(unittest.TestCase):
    """The decisions in tools/agent_profiles.toml hold for the manifests of the repo."""

    @classmethod
    def setUpClass(cls) -> None:
        cls.code, cls.out, cls.err = run_main("--format", "json")
        cls.data = json.loads(cls.out.split("\n}\n")[0] + "\n}")

    def test_passes(self):
        self.assertEqual(self.code, 0, self.err)
        self.assertRegex(self.out, r"operations checked: 0 errors, \d+ warnings")

    def test_observer_profile_reads_only(self):
        ops = {o["name"]: o for o in self.data["operations"]}
        observer = set(self.data["observer"])
        self.assertIn("org.vilna.mcp.files.read", observer)
        self.assertIn("org.vilna.mcp.weather.weather_now", observer)
        for name in (
            "org.vilna.mcp.mail.read_message",
            "org.vilna.mcp.files.write",
            "org.vilna.mcp.apps.search",
            "org.vilna.mcp.desktop.lock_screen",
        ):
            self.assertNotIn(name, observer)
        for name in observer:
            self.assertIn(ops[name]["level"], ("R0", "R1"))
            self.assertEqual(ops[name]["writes"], "no", name)

    def test_forbidden_to_agents(self):
        forbidden = set(self.data["forbidden_to_agents"])
        for name in (
            "org.vilna.mcp.mail.send",
            "org.vilna.mcp.system.rollback",
            "org.vilna.mcp.atspi.activate",
            "org.vilna.mcp.vpn.killswitch_off",
        ):
            self.assertIn(name, forbidden)
        self.assertNotIn("org.vilna.mcp.atspi.read_window", forbidden)

    def test_markdown_and_wrong_calls(self):
        code, out, _err = run_main()
        self.assertEqual(code, 0)
        self.assertIn("| org.vilna.mcp.files | read | R1 | yes |", out)
        self.assertEqual(run_main("--format", "html")[0], 2)
        self.assertEqual(run_main("--bogus")[0], 2)
        code, _out, err = run_main("--profiles", "/nonexistent/agent_profiles.toml")
        self.assertEqual(code, 1)
        self.assertIn("missing", err)

    def test_output_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp, "table.md")
            code, out, _err = run_main("--output", str(target))
            self.assertEqual(code, 0)
            self.assertIn("| Tool |", target.read_text(encoding="utf-8"))
            self.assertNotIn("| Tool |", out)


if __name__ == "__main__":
    unittest.main()
