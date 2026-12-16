#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Tests for tools/check_store_picks.py on made-up picks and showcases (ADR 0012, 0037).

Every app id, licence and text here is invented for the test, apart from the
well-known closed programs the check must catch. Nothing uses the network.

Run: python3 tools/test_check_store_picks.py
"""

from __future__ import annotations

import contextlib
import copy
import io
import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.dont_write_bytecode = True
ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))

import check_store_picks as csp  # after sys.path.insert above

LANGUAGES = (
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
)
# One made-up word per language: section titles, hooks and reasons use them.
WORDS = {
    "uk": "Добірка",
    "en": "Picks",
    "es": "Selección",
    "pl": "Wybór",
    "de": "Auswahl",
    "fr": "Sélection",
    "it": "Selezione",
    "ro": "Selecție",
    "cs": "Výběr",
    "lt": "Rinkinys",
    "ca": "Selecció",
    "ca@valencia": "Selecció",
    "gl": "Escolma",
    "eu": "Hautaketa",
    "pt": "Seleção",
}
CATEGORIES = (
    "work",
    "ai",
    "development",
    "internet",
    "creativity",
    "music",
    "games",
    "learning",
    "privacy",
    "system",
)
STEAM = "com.valvesoftware.Steam"


def toml_value(value: object) -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, int):
        return str(value)
    if isinstance(value, list):
        return "[" + ", ".join(toml_value(v) for v in value) + "]"
    text = str(value)
    out = []
    for ch in text:
        if ch in ('"', "\\"):
            out.append("\\" + ch)
        elif ord(ch) < 0x20 or ord(ch) == 0x7F:
            out.append(f"\\u{ord(ch):04x}")
        else:
            out.append(ch)
    return '"' + "".join(out) + '"'


def to_toml(data: dict) -> str:
    """A small TOML writer for the shapes of the store files (tables and arrays of tables)."""
    lines: list[str] = []

    def table(prefix: str, body: dict, array: bool) -> None:
        lines.append(("[[%s]]" if array else "[%s]") % prefix)
        nested = []
        for k, v in body.items():
            if isinstance(v, dict):
                nested.append((k, v))
            elif k == "decided":
                lines.append(f"{k} = {v}")
            else:
                lines.append(f"{toml_value(k)} = {toml_value(v)}")
        for k, v in nested:
            table(f"{prefix}.{k}", v, False)

    for k, v in data.items():
        if not isinstance(v, (dict, list)) or (
            isinstance(v, list) and not all(isinstance(i, dict) for i in v)
        ):
            lines.append(f"{k} = {toml_value(v)}")
    for k, v in data.items():
        if isinstance(v, dict):
            table(k, v, False)
        elif isinstance(v, list) and v and all(isinstance(i, dict) for i in v):
            for item in v:
                table(k, item, True)
    return "\n".join(lines) + "\n"


def titles() -> dict:
    return {lang: WORDS[lang] for lang in LANGUAGES}


def app(cat: str, n: int, **extra: object) -> dict:
    a = {
        "id": f"org.example.{cat.capitalize()}{n}",
        "category": cat,
        "license": "GPL-3.0-or-later",
        "source": "flathub-verified",
        "default": False,
        "why": f"Вигадана програма {n} для розділу {cat}.",
    }
    a.update(extra)
    return a


def text(app_id: str, trust: list[str], languages: tuple[str, ...] = ("uk", "en")) -> dict:
    return {
        "id": app_id,
        "trust": trust,
        "hook": {lang: f"{WORDS[lang]} — {app_id}" for lang in languages},
        "reasons": {lang: [f"{WORDS[lang]} {i}" for i in (1, 2, 3)] for lang in languages},
    }


def slot(page: str, position: int, kind: str, app_id: str) -> dict:
    return {
        "page": page,
        "position": position,
        "kind": kind,
        "app": app_id,
        "start": "2026-12-01",
        "headline": {"uk": "Заголовок", "en": "Headline"},
    }


def fake() -> dict:
    """A small valid set of the five store files and the jobs file."""
    apps = [app(cat, n) for cat in CATEGORIES for n in (1, 2, 3)]
    sections = [
        {
            "id": cat,
            "colors": ["#112233", "#445566"],
            "categories": [f"Cat{cat.capitalize()}"],
            "title": titles(),
        }
        for cat in CATEGORIES
    ]
    sections.append(
        {"id": "other", "colors": ["#778899", "#AABBCC"], "categories": [], "title": titles()}
    )
    return {
        "picks": {
            "section": {"selector": "vilna", "title": titles()},
            "categories": {cat: cat.capitalize() for cat in CATEGORIES},
            "app": apps,
        },
        "sections": {"section": sections},
        "showcase": {
            "sponsored_enabled": False,
            "slot": [
                slot("home", 1, "editorial", "org.example.Work1"),
                slot("games", 1, "vilna-pick", "org.example.Games1"),
                slot("games", 2, "editorial", STEAM),
                slot("ai", 1, "editorial", "org.example.Wrapper"),
            ],
        },
        "hidden": {
            "app": [
                {
                    "id": "org.example.Doubtful",
                    "reason": "Вигадана сумнівна програма.",
                    "decided": "2026-12-02",
                }
            ]
        },
        "texts": {
            "app": [
                text("org.example.Work1", ["free", "verified-author"]),
                text("org.example.Games1", ["free"]),
                text(STEAM, ["nonfree"]),
                text("org.example.Wrapper", []),
            ]
        },
        "jobs": {
            "default_max": 2,
            "job": [
                {
                    "id": "players",
                    "title": "playing",
                    "apps": ["org.example.Music1", "org.example.Music2"],
                }
            ],
        },
        "metainfo": {"org.example.Wrapper": "Apache-2.0"},
    }


class Base(unittest.TestCase):
    def setUp(self) -> None:
        self.data = fake()

    def run_check(self, data: dict | None = None, *flags: str) -> tuple[int, str, str]:
        data = self.data if data is None else data
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            store = root / "store"
            store.mkdir()
            (root / "picks.toml").write_text(to_toml(data["picks"]), encoding="utf-8")
            for name in ("sections", "showcase", "hidden", "texts"):
                (store / f"{name}.toml").write_text(to_toml(data[name]), encoding="utf-8")
            (root / "jobs.toml").write_text(to_toml(data["jobs"]), encoding="utf-8")
            third = root / "thirdparty"
            for app_id, lic in data["metainfo"].items():
                folder = third / app_id.rsplit(".", 1)[-1].lower()
                folder.mkdir(parents=True)
                (folder / f"{app_id}.metainfo.xml").write_text(
                    f"<component>\n  <id>{app_id}</id>\n"
                    f"  <project_license>{lic}</project_license>\n</component>\n",
                    encoding="utf-8",
                )
            third.mkdir(exist_ok=True)
            return self.call(
                [
                    "--picks",
                    str(root / "picks.toml"),
                    "--store",
                    str(store),
                    "--jobs",
                    str(root / "jobs.toml"),
                    "--thirdparty",
                    str(third),
                    *flags,
                ]
            )

    @staticmethod
    def call(argv: list[str]) -> tuple[int, str, str]:
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = csp.main(argv)
        return code, out.getvalue(), err.getvalue()

    def assertFails(self, needle: str, data: dict | None = None, *flags: str) -> str:
        code, _out, err = self.run_check(data, *flags)
        self.assertEqual(code, 1, err)
        self.assertIn(needle, err)
        return err

    def pick(self, app_id: str) -> dict:
        return next(a for a in self.data["picks"]["app"] if a["id"] == app_id)


class RealData(unittest.TestCase):
    """The committed picks and showcase pass; old SPDX ids are only warnings."""

    def test_the_repository_passes(self) -> None:
        code, out, err = Base.call([])
        self.assertEqual(code, 0, err)
        self.assertIn("0 errors", out)
        self.assertNotIn("error:", err)


class FakePicks(Base):
    def test_a_good_set_passes_in_fifteen_languages(self) -> None:
        for t in self.data["texts"]["app"]:
            t.update(text(t["id"], t["trust"], LANGUAGES))
        code, out, err = self.run_check()
        self.assertEqual((code, err), (0, ""))
        self.assertIn("0 errors, 0 warnings", out)

    def test_thirteen_apps_in_a_section(self) -> None:
        self.data["picks"]["app"] += [app("games", n) for n in range(4, 14)]
        self.assertFails("ADR 0012 allows 12")

    def test_twelve_apps_in_a_section_are_fine(self) -> None:
        self.data["picks"]["app"] += [app("games", n) for n in range(4, 13)]
        self.assertEqual(self.run_check()[0], 0)

    def test_not_reverse_dns(self) -> None:
        self.pick("org.example.Work2")["id"] = "example-app"
        self.assertFails("reverse-DNS")

    def test_listed_twice_and_in_another_case(self) -> None:
        self.data["picks"]["app"].append(app("work", 1))
        self.assertFails("listed twice")
        self.data = fake()
        self.data["picks"]["app"].append(app("work", 9, id="org.example.work1"))
        self.assertFails("differ only in case")

    def test_lookalike_id(self) -> None:
        # a Cyrillic «о» inside a word: the package builders take it, Flatpak does not
        self.pick("org.example.Work2")["id"] = "org.example.W\u043erk2"
        err = self.assertFails("letters outside ASCII")
        self.assertIn("org.example.W\u043erk2", err)
        self.assertNotIn("reverse-DNS", err)

    def test_overlong_id(self) -> None:
        long_id = "org.example." + "A" * 250
        self.data["picks"]["app"].append(app("system", 9, id=long_id))
        self.assertFails("longer than 255")


class Licences(Base):
    def test_spdx_expressions(self) -> None:
        good = [
            "MIT",
            "MIT OR Apache-2.0",
            "(MIT OR Apache-2.0) AND BSD-3-Clause",
            "GPL-2.0-or-later WITH Classpath-exception-2.0",
            "Apache-2.0+",
            "proprietary",
        ]
        for lic in good:
            with self.subTest(lic=lic):
                self.assertEqual(csp.licence_problem(lic), (None, []))
        bad = [
            "GPLv3",
            "MIT OR",
            "(MIT",
            "MIT)",
            "MIT Apache-2.0",
            "MIT WITH Nothing",
            "LicenseRef-mine",
            "",
            "MIT; rm -rf /",
            3,
        ]
        for lic in bad:
            with self.subTest(lic=lic):
                self.assertIsNotNone(csp.licence_problem(lic)[0])
        self.assertEqual(
            csp.licence_problem("GPL-3.0 AND LGPL-2.1"), (None, ["GPL-3.0", "LGPL-2.1"])
        )

    def test_not_spdx_fails(self) -> None:
        self.pick("org.example.Work2")["license"] = "GPLv3"
        self.assertFails("is not an SPDX licence id")

    def test_old_id_is_a_warning_and_strict_fails(self) -> None:
        self.pick("org.example.Work2")["license"] = "GPL-3.0"
        code, out, err = self.run_check()
        self.assertEqual(code, 0, err)
        self.assertIn("warning:", err)
        self.assertIn("GPL-3.0-only or GPL-3.0-or-later", err)
        self.assertIn("1 warnings", out)
        self.assertFails("old SPDX id", None, "--strict")

    def test_proprietary_never_in_the_picks(self) -> None:
        self.pick("org.example.Work2")["license"] = "LicenseRef-proprietary"
        self.assertFails("is not free (ADR 0012)")

    def test_unknown_licence_of_a_banner_app(self) -> None:
        self.data["metainfo"] = {}
        self.assertFails('the licence of "org.example.Wrapper" is unknown')

    def test_bad_metainfo_licence(self) -> None:
        self.data["metainfo"] = {"org.example.Wrapper": "Free for all"}
        self.assertFails("metainfo licence")


class NonFree(Base):
    def test_steam_on_a_vilna_pick_slot(self) -> None:
        self.data["showcase"]["slot"][2]["kind"] = "vilna-pick"
        err = self.assertFails("only an editorial choice")
        self.assertIn("not in «Рекомендовано Vilna»", err)

    def test_steam_on_a_sponsored_slot(self) -> None:
        s = self.data["showcase"]
        s["sponsored_enabled"] = True
        s["slot"][2].update(
            kind="sponsored",
            end="2026-12-07",
            sponsor={"name": "Example Studio", "payer": "Example Studio S.L."},
        )
        self.assertFails("only an editorial choice")

    def test_steam_without_the_mark(self) -> None:
        self.data["texts"]["app"][2]["trust"] = []
        self.assertFails("needs the «nonfree» mark")

    def test_steam_without_any_text(self) -> None:
        del self.data["texts"]["app"][2]
        err = self.assertFails("needs the «nonfree» mark")
        self.assertIn("has no text in texts.toml", err)

    def test_steam_in_the_picks_even_with_a_free_licence(self) -> None:
        self.data["picks"]["app"].append(app("games", 9, id=STEAM, license="MIT"))
        self.assertFails("is a closed program; the picks take only free ones")

    def test_proprietary_metainfo_needs_the_mark(self) -> None:
        self.data["metainfo"] = {"org.example.Wrapper": "LicenseRef-proprietary"}
        self.assertFails("needs the «nonfree» mark")
        self.data["texts"]["app"][3]["trust"] = ["nonfree"]
        self.assertEqual(self.run_check()[0], 0)

    def test_nonfree_mark_on_a_free_program(self) -> None:
        self.data["texts"]["app"][3]["trust"] = ["nonfree"]
        self.assertFails("its metainfo says")
        self.data = fake()
        self.data["texts"]["app"][1]["trust"] = ["nonfree"]
        self.assertFails("«nonfree» only for an app outside picks.toml")


class SameJob(Base):
    def test_over_the_limit(self) -> None:
        self.data["jobs"]["job"][0]["apps"].append("org.example.Music3")
        self.assertFails("has 3 apps for the same job")

    def test_own_limit_and_other_sections(self) -> None:
        job = self.data["jobs"]["job"][0]
        job["apps"] += ["org.example.Music3", "org.example.Games2"]
        job["max"] = 3
        self.assertEqual(self.run_check()[0], 0)

    def test_an_app_not_in_the_picks_is_a_warning(self) -> None:
        self.data["jobs"]["job"][0]["apps"].append("org.example.Gone")
        code, _out, err = self.run_check()
        self.assertEqual(code, 0)
        self.assertIn("is not in picks.toml", err)

    def test_broken_jobs_file(self) -> None:
        cases = {
            "max must be a whole number": {"max": 0},
            "apps must be a list": {"apps": "org.example.Music1"},
            "bad id": {"id": "Players!"},
            "unknown field": {"limit": 2},
        }
        for needle, change in cases.items():
            with self.subTest(needle=needle):
                self.data = fake()
                self.data["jobs"]["job"][0].update(change)
                self.assertFails(needle)


class Descriptions(Base):
    def test_why_is_empty_or_not_ukrainian(self) -> None:
        self.pick("org.example.Work2")["why"] = " "
        self.assertFails("why is empty")
        self.data = fake()
        self.data["picks"]["app"][1]["why"] = "Only English here."
        self.assertFails("why must be in Ukrainian")

    def test_banner_app_needs_uk_and_en(self) -> None:
        del self.data["texts"]["app"][0]["hook"]["en"]
        self.assertFails("hook has no proper en")
        self.data = fake()
        del self.data["texts"]["app"][0]
        self.assertFails("has no text in texts.toml")


class Hostile(Base):
    """The files are data: whatever they hold is quoted, never obeyed, never a traceback."""

    def test_control_and_bidi_characters_are_shown_escaped(self) -> None:
        self.data["picks"]["app"][1]["why"] = "\x1b[31mred\u202etxt.exe\x07"
        err = self.assertFails("why must be in Ukrainian")
        self.assertNotIn("\x1b", err)
        self.assertNotIn("\u202e", err)
        self.assertIn("\\u001b[31mred\\u202etxt.exe\\u0007", err)

    def test_long_values_are_cut(self) -> None:
        self.data["picks"]["app"][1]["license"] = "X" * 5000
        err = self.assertFails("is not an SPDX licence id")
        self.assertLess(max(len(line) for line in err.splitlines()), 400)

    def test_broken_files(self) -> None:
        for name, payload in {
            "binary": b"\x00\xff\xfe\x00junk",
            "utf-16": "app = 1\n".encode("utf-16"),
            "not toml": b"[[app]\nid = \n",
        }.items():
            with self.subTest(name=name), tempfile.TemporaryDirectory() as tmp:
                bad = Path(tmp) / "picks.toml"
                bad.write_bytes(payload)
                code, _out, err = self.call(["--picks", str(bad)])
                self.assertEqual(code, 1)
                self.assertIn("picks.toml:", err)
                self.assertNotIn("Traceback", err)

    def test_links_big_files_and_folders_are_refused(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            real = root / "real.toml"
            real.write_text("x = 1\n", encoding="utf-8")
            link = root / "picks.toml"
            os.symlink(real, link)
            code, _out, err = self.call(["--picks", str(link)])
            self.assertEqual(code, 1)
            self.assertIn("symbolic link", err)
            big = root / "big.toml"
            with big.open("wb") as f:
                f.truncate(csp.MAX_BYTES + 1)
            self.assertIn("is not a real one", self.call(["--picks", str(big)])[2])
            self.assertIn("not a regular file", self.call(["--picks", str(root)])[2])

    def test_strange_shapes_end_in_words(self) -> None:
        shapes = [
            lambda d: d["picks"].update(app="not a list"),
            lambda d: d["texts"].update(app=[1, "two"]),
            lambda d: d["showcase"].update(slot={"page": "home"}),
            lambda d: d["hidden"].update(app="x"),
            lambda d: d["jobs"].update(job=[1]),
        ]
        for n, change in enumerate(shapes):
            with self.subTest(shape=n):
                data = copy.deepcopy(fake())
                change(data)
                code, _out, err = self.run_check(data)
                self.assertEqual(code, 1, err)
                self.assertTrue(err.strip())
                self.assertNotIn("Traceback", err)

    def test_bad_calls(self) -> None:
        self.assertEqual(self.call(["--no-such-flag"])[0], 2)
        self.assertEqual(self.call(["--help"])[0], 0)

    def test_messages_are_gettext_keys(self) -> None:
        self.assertEqual(
            csp._("store picks: {e} errors, {w} warnings"), "store picks: {e} errors, {w} warnings"
        )


if __name__ == "__main__":
    unittest.main()
