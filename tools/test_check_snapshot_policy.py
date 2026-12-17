#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Tests for tools/check_snapshot_policy.py (D193).

All configs and listings are invented and live in a temporary folder.
The tests never run snapper and never touch the system as root.
"""

from __future__ import annotations

import json
import os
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

import check_snapshot_policy as sp  # noqa: E402

TOOL = TOOLS / "check_snapshot_policy.py"
ON = {**os.environ, "VILNA_SNAPSHOT_POLICY": "1"}
OFF = {k: v for k, v in os.environ.items() if k != "VILNA_SNAPSHOT_POLICY"}

GOOD = {
    "SUBVOLUME": '"/home/test"',
    "FSTYPE": '"btrfs"',
    "TIMELINE_CREATE": '"no"',
    "TIMELINE_CLEANUP": '"no"',
    "NUMBER_CLEANUP": '"yes"',
    "NUMBER_MIN_AGE": '"86400"',
    "NUMBER_LIMIT": '"2-1000"',
    "FREE_LIMIT": '"0.2"',
    "SPACE_LIMIT": '"0.5"',
    "EMPTY_PRE_POST_CLEANUP": '"yes"',
    "EMPTY_PRE_POST_MIN_AGE": '"1800"',
}

HEADER = (
    " # | Type   | Pre # | Date                     | User | Cleanup | Description     | Userdata\n"
    "---+--------+-------+--------------------------+------+---------+------------------+---------\n"
)
PAIR = HEADER + (
    "0  | single |       |                          | root |         | current          |\n"
    "1  | pre    |       | Tue 01 Dec 2026 10:00:00 | root | number  | Mitos: before a1| mitos=a1\n"
    "2  | post   |     1 | Tue 01 Dec 2026 10:00:05 | root | number  | Mitos: after a1 | mitos=a1\n"
)


def config_text(changes: dict[str, str | None] | None = None) -> str:
    values = dict(GOOD)
    for key, value in (changes or {}).items():
        if value is None:
            values.pop(key, None)
        else:
            values[key] = value
    return "".join(f"{k}={v}\n" for k, v in values.items())


class Base(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp(prefix="csp193-"))
        self.cfg = self.tmp / "configs"
        self.cfg.mkdir()

    def tearDown(self) -> None:
        shutil.rmtree(self.tmp, ignore_errors=True)

    def put_config(self, name: str, text: str | bytes) -> Path:
        p = self.cfg / name
        if isinstance(text, bytes):
            p.write_bytes(text)
        else:
            p.write_text(text, encoding="utf-8")
        return p

    def put(self, name: str, text: str | bytes) -> str:
        p = self.tmp / name
        if isinstance(text, bytes):
            p.write_bytes(text)
        else:
            p.write_text(text, encoding="utf-8")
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

    def check(self, listing: str | None = PAIR, *opts: str, changes=None, name="mitos-1000"):
        self.put_config(name, config_text(changes))
        args = ["check", "--configs", str(self.cfg)]
        if listing is not None:
            args += ["--list", self.put("list.txt", listing)]
        r = self.run_tool(*args, "--json", *opts)
        return r, (json.loads(r.stdout) if r.stdout.strip() else None)

    def verdict(self, *a, **kw) -> str:
        r, doc = self.check(*a, **kw)
        self.assertIsNotNone(doc, r.stderr)
        return doc["verdict"]


class Policy(Base):
    def test_good_policy_is_yes(self) -> None:
        r, doc = self.check()
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(doc["verdict"], "yes")
        self.assertEqual(doc["format"], "vilna-snapshot-policy/1")

    def test_text_output(self) -> None:
        self.put_config("mitos-1000", config_text())
        r = self.run_tool("check", str(self.cfg), self.put("l.txt", PAIR))
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertTrue(r.stdout.startswith("Enough for undo within 24 h: yes"))

    def test_no_listing_is_unknown(self) -> None:
        self.assertEqual(self.verdict(None), "unknown")

    def test_number_min_age_too_short(self) -> None:
        self.assertEqual(self.verdict(changes={"NUMBER_MIN_AGE": '"3600"'}), "no")

    def test_number_cleanup_off_ignores_min_age(self) -> None:
        self.assertEqual(
            self.verdict(changes={"NUMBER_CLEANUP": '"no"', "NUMBER_MIN_AGE": '"60"'}), "yes"
        )

    def test_defaults_when_keys_missing(self) -> None:
        # Snapper's default NUMBER_MIN_AGE is 1800 s: less than a day.
        self.assertEqual(
            self.verdict(changes={"NUMBER_MIN_AGE": None, "NUMBER_CLEANUP": None}), "no"
        )

    def test_timeline_cleanup_min_age(self) -> None:
        self.assertEqual(
            self.verdict(changes={"TIMELINE_CLEANUP": '"yes"', "TIMELINE_MIN_AGE": '"1800"'}), "no"
        )
        shutil.rmtree(self.cfg)
        self.cfg.mkdir()
        self.assertEqual(
            self.verdict(changes={"TIMELINE_CLEANUP": '"yes"', "TIMELINE_MIN_AGE": '"86400"'}),
            "yes",
        )

    def test_hours_option(self) -> None:
        self.assertEqual(
            self.verdict(PAIR, "--hours", "0.5", changes={"NUMBER_MIN_AGE": '"3600"'}), "yes"
        )

    def test_number_limit_zero(self) -> None:
        self.assertEqual(self.verdict(changes={"NUMBER_LIMIT": '"0"'}), "no")

    def test_number_limit_bad(self) -> None:
        self.assertEqual(self.verdict(changes={"NUMBER_LIMIT": '"many"'}), "unknown")

    def test_timeline_limit_bad(self) -> None:
        self.assertEqual(self.verdict(changes={"TIMELINE_LIMIT_HOURLY": '"x"'}), "unknown")

    def test_bad_yes_no(self) -> None:
        self.assertEqual(self.verdict(changes={"NUMBER_CLEANUP": '"maybe"'}), "unknown")

    def test_bad_min_age(self) -> None:
        self.assertEqual(self.verdict(changes={"NUMBER_MIN_AGE": '"1 day"'}), "unknown")

    def test_space_limit_bad(self) -> None:
        for value in ('"1.5"', '"0"', '"nan"', '"half"', '"-0.2"'):
            with self.subTest(value=value):
                shutil.rmtree(self.cfg)
                self.cfg.mkdir()
                self.assertEqual(self.verdict(changes={"SPACE_LIMIT": value}), "no")

    def test_free_limit_bad(self) -> None:
        self.assertEqual(self.verdict(changes={"FREE_LIMIT": '"2"'}), "no")

    def test_qgroup(self) -> None:
        self.assertEqual(self.verdict(changes={"QGROUP": '"1/5"'}), "yes")
        shutil.rmtree(self.cfg)
        self.cfg.mkdir()
        self.assertEqual(self.verdict(changes={"QGROUP": '"abc"'}), "no")

    def test_home_not_included(self) -> None:
        self.put_config("root", config_text({"SUBVOLUME": '"/"'}))
        r = self.run_tool(
            "check", "--configs", str(self.cfg), "--list", self.put("l", PAIR), "--json"
        )
        self.assertEqual(r.returncode, 1, r.stderr)
        self.assertIn("no snapper config takes snapshots of /home", r.stdout)

    def test_home_inside_root(self) -> None:
        self.put_config("root", config_text({"SUBVOLUME": '"/"'}))
        r = self.run_tool(
            "check",
            "--configs",
            str(self.cfg),
            "--list",
            self.put("l", PAIR),
            "--home-subvolume",
            "no",
            "--json",
        )
        self.assertEqual(r.returncode, 0, r.stderr + r.stdout)

    def test_home_config_by_subvolume(self) -> None:
        self.assertEqual(self.verdict(name="home"), "yes")

    def test_subvolume_missing(self) -> None:
        self.put_config("other", config_text({"SUBVOLUME": None}))
        r = self.run_tool(
            "check", "--configs", str(self.cfg), "--list", self.put("l", PAIR), "--json"
        )
        self.assertEqual(json.loads(r.stdout)["verdict"], "unknown")

    def test_keyring_subvolume(self) -> None:
        self.assertEqual(self.verdict(changes={"SUBVOLUME": '"/home/test/keyrings"'}), "no")

    def test_keyring_in_other_config(self) -> None:
        self.put_config("mitos-1000", config_text())
        self.put_config("secrets", config_text({"SUBVOLUME": '"/var/lib/secrets"'}))
        r = self.run_tool("check", "--configs", str(self.cfg), "--list", self.put("l", PAIR))
        self.assertEqual(r.returncode, 1)

    def test_secret_in_description_hidden(self) -> None:
        listing = (
            PAIR + "3  | single |       | Tue 01 Dec 2026 11:00:00 | root |  | backup keyring |\n"
        )
        r, doc = self.check(listing)
        self.assertEqual(doc["verdict"], "no")
        self.assertNotIn("backup keyring", r.stdout)


class Listings(Base):
    def test_json_listing(self) -> None:
        doc = {
            "mitos-1000": [
                {
                    "number": 1,
                    "type": "pre",
                    "description": "Mitos: before a",
                    "userdata": {"mitos": "a"},
                },
                {
                    "number": 2,
                    "type": "post",
                    "pre-number": 1,
                    "description": "Mitos: after a",
                    "userdata": {"mitos": "a"},
                },
            ]
        }
        self.assertEqual(self.verdict(json.dumps(doc)), "yes")

    def test_listing_without_userdata_column(self) -> None:
        listing = (
            " # | Type   | Pre # | Date | User | Cleanup | Description\n"
            "---+--------+-------+------+------+---------+-------------\n"
            "1  | pre    |       |      | root | number  | Mitos: before a1\n"
            "2  | post   |     1 |      | root | number  | Mitos: after a1\n"
        )
        self.assertEqual(self.verdict(listing), "yes")

    def test_other_snapshots_only(self) -> None:
        listing = HEADER + "1  | single |       |  | root | timeline | timeline |\n"
        self.assertEqual(self.verdict(listing), "no")

    def test_before_without_after(self) -> None:
        listing = HEADER + "1  | pre    |       |  | root | number  | Mitos: before a1| mitos=a1\n"
        r, doc = self.check(listing)
        self.assertEqual(doc["verdict"], "no")
        self.assertIn("no complete pair", r.stdout)

    def test_post_pointing_elsewhere(self) -> None:
        listing = HEADER + (
            "1  | pre    |       |  | root | number  | Mitos: before a1| mitos=a1\n"
            "2  | post   |     9 |  | root | number  | Mitos: after a1 | mitos=a1\n"
        )
        self.assertEqual(self.verdict(listing), "no")

    def test_config_sections(self) -> None:
        listing = (
            "Config: root\n"
            + HEADER
            + "1  | single |  |  | root |  | timeline |\n"
            + "Config: mitos-1000\n"
            + PAIR
        )
        self.assertEqual(self.verdict(listing), "yes")

    def test_unicode_table_lines(self) -> None:
        listing = PAIR.replace("---+----", "───┼────")
        self.assertEqual(self.verdict(listing), "yes")


class HostileConfigs(Base):
    def codes(self, text: str | bytes, listing: str | bytes = PAIR) -> subprocess.CompletedProcess:
        self.put_config("mitos-1000", text)
        return self.run_tool("check", "--configs", str(self.cfg), "--list", self.put("l", listing))

    def test_duplicate_key(self) -> None:
        r = self.codes(config_text() + 'NUMBER_MIN_AGE="1"\n')
        self.assertEqual(r.returncode, 2)
        self.assertIn("set twice", r.stderr)

    def test_long_value(self) -> None:
        start = time.monotonic()
        r = self.codes(config_text({"NUMBER_LIMIT": '"' + "9" * 900_000 + '"'}))
        self.assertEqual(r.returncode, 2)
        self.assertLess(time.monotonic() - start, 30)
        r = self.codes(config_text({"SUBVOLUME": '"/home/' + "a" * 60_000 + '"'}))
        self.assertIn(r.returncode, (0, 1, 2))

    def test_nul(self) -> None:
        self.assertEqual(self.codes(config_text().encode() + b"X=\x00\n").returncode, 2)
        self.assertEqual(self.codes(config_text(), PAIR.encode() + b"\x00").returncode, 2)

    def test_quotes(self) -> None:
        r = self.codes(config_text({"SUBVOLUME": '"/home/test'}))
        self.assertEqual(r.returncode, 2)
        self.assertIn("unclosed quote", r.stderr)
        self.assertEqual(self.codes(config_text({"SUBVOLUME": "'/home/test'"})).returncode, 0)

    def test_not_key_value(self) -> None:
        self.assertEqual(self.codes(config_text() + "garbage line\n").returncode, 2)
        self.assertEqual(self.codes(config_text() + "lower=1\n").returncode, 2)

    def test_not_utf8_and_bom(self) -> None:
        self.assertEqual(self.codes(b"\xff\xfe" + config_text().encode()).returncode, 2)
        self.assertEqual(self.codes(b"\xef\xbb\xbf" + config_text().encode()).returncode, 0)

    def test_too_big(self) -> None:
        big = self.cfg / "mitos-1000"
        with big.open("wb") as fh:
            fh.truncate(sp.MAX_CONFIG_BYTES + 1)
        r = self.run_tool("check", "--configs", str(self.cfg))
        self.assertEqual(r.returncode, 2)
        self.assertIn("larger than", r.stderr)

    def test_links_and_folders_skipped(self) -> None:
        self.put_config("mitos-1000", config_text())
        os.symlink("/nonexistent-target", self.cfg / "dangling")
        (self.cfg / "sub").mkdir()
        r = self.run_tool("check", "--configs", str(self.cfg), "--list", self.put("l", PAIR))
        self.assertEqual(r.returncode, 0, r.stderr)

    def test_folder_problems(self) -> None:
        self.assertEqual(self.run_tool("check", "--configs", str(self.tmp / "nope")).returncode, 2)
        self.assertEqual(self.run_tool("check", "--configs", self.put("file", "x")).returncode, 2)
        os.symlink(self.cfg, self.tmp / "linkdir")
        self.assertEqual(
            self.run_tool("check", "--configs", str(self.tmp / "linkdir")).returncode, 2
        )
        self.assertEqual(self.run_tool("check", "--configs", str(self.cfg)).returncode, 2)

    def test_fifo_config(self) -> None:
        os.mkfifo(self.cfg / "mitos-1000")
        r = self.run_tool("check", "--configs", str(self.cfg))
        self.assertEqual(r.returncode, 2)

    def test_odd_config_name(self) -> None:
        self.put_config("mitos-1000", config_text())
        self.put_config("bad name", config_text())
        self.assertEqual(self.run_tool("check", "--configs", str(self.cfg)).returncode, 2)

    def test_hidden_characters_in_output(self) -> None:
        r = self.codes(config_text({"NUMBER_MIN_AGE": '"1\u202e2"'}))
        self.assertNotIn("\u202e", r.stdout + r.stderr)


class HostileListings(Base):
    def codes(self, listing: str | bytes) -> int:
        self.put_config("mitos-1000", config_text())
        return self.run_tool(
            "check", "--configs", str(self.cfg), "--list", self.put("l", listing)
        ).returncode

    def test_not_a_listing(self) -> None:
        self.assertEqual(self.codes("hello world\n"), 2)

    def test_bad_number(self) -> None:
        self.assertEqual(self.codes(HEADER + "x  | pre |  |  | root |  | Mitos: before a |\n"), 2)

    def test_json_broken(self) -> None:
        self.assertEqual(self.codes('{"mitos-1000": ['), 2)
        self.assertEqual(self.codes("[]"), 2)
        self.assertEqual(self.codes('{"mitos-1000": {}}'), 2)
        self.assertEqual(self.codes('{"mitos-1000": [1]}'), 2)
        self.assertEqual(self.codes('{"mitos-1000": [{"type": "pre"}]}'), 2)

    def test_json_duplicates_and_nan(self) -> None:
        self.assertEqual(self.codes('{"a": [], "a": []}'), 2)
        self.assertEqual(self.codes('{"a": [{"number": NaN}]}'), 2)

    def test_json_deep(self) -> None:
        self.assertEqual(self.codes("[" * 100_000 + "]" * 100_000), 2)
        self.assertEqual(self.codes('{"a": ' + "[" * 70 + "]" * 70 + "}"), 2)

    def test_long_line(self) -> None:
        start = time.monotonic()
        self.assertEqual(self.codes(PAIR + "1 | pre |" + "x" * 100_000 + "\n"), 2)
        self.assertLess(time.monotonic() - start, 30)

    def test_many_rows(self) -> None:
        rows = "".join(f"{i}  | single |  |  | root |  | timeline |\n" for i in range(1, 20_000))
        start = time.monotonic()
        self.assertEqual(self.codes(PAIR + rows), 0)
        self.assertLess(time.monotonic() - start, 30)

    def test_bidi_in_listing(self) -> None:
        self.put_config("mitos-1000", config_text())
        listing = PAIR + "3  | single |  |  | root |  | \u202eevil |\n"
        r = self.run_tool("check", "--configs", str(self.cfg), "--list", self.put("l", listing))
        self.assertNotIn("\u202e", r.stdout)


class CommandLine(Base):
    def test_switched_off(self) -> None:
        self.put_config("mitos-1000", config_text())
        r = self.run_tool("check", "--configs", str(self.cfg), env=OFF)
        self.assertEqual(r.returncode, 2)
        self.assertIn("switched off", r.stderr)
        self.assertEqual(self.run_tool("--help", env=OFF).returncode, 0)

    def test_flag_values(self) -> None:
        self.put_config("mitos-1000", config_text())
        for value, want in (("1", 0), ("true", 0), ("yes", 0), ("0", 2), ("", 2)):
            with self.subTest(value=value):
                env = {**os.environ, "VILNA_SNAPSHOT_POLICY": value}
                r = self.run_tool(
                    "check", "--configs", str(self.cfg), "--list", self.put("l", PAIR), env=env
                )
                self.assertEqual(r.returncode, want)

    def test_wrong_calls(self) -> None:
        self.put_config("mitos-1000", config_text())
        self.assertEqual(self.run_tool().returncode, 2)
        self.assertEqual(self.run_tool("list", "--configs", str(self.cfg)).returncode, 2)
        self.assertEqual(self.run_tool("check").returncode, 2)
        self.assertEqual(self.run_tool("check", "--nope").returncode, 2)
        for hours in ("0", "-1", "nan", "inf", "99999"):
            with self.subTest(hours=hours):
                r = self.run_tool("check", "--configs", str(self.cfg), "--hours", hours)
                self.assertEqual(r.returncode, 2)
        r = self.run_tool("check", "--configs", str(self.cfg), "a", "b", "c")
        self.assertEqual(r.returncode, 2)

    def test_never_runs_snapper(self) -> None:
        source = TOOL.read_text(encoding="utf-8")
        self.assertNotIn("subprocess", source)
        self.assertNotIn("os.system", source)


class Stricter(Base):
    """Cases added after the first mutation run."""

    def full(self, *extra: str):
        return self.run_tool(
            "check", "--configs", str(self.cfg), "--list", self.put("l", PAIR), *extra
        )

    def test_folder_symlink_message(self) -> None:
        self.put_config("mitos-1000", config_text())
        os.symlink(self.cfg, self.tmp / "linkdir")
        r = self.run_tool(
            "check", "--configs", str(self.tmp / "linkdir"), "--list", self.put("l", PAIR)
        )
        self.assertEqual(r.returncode, 2)
        self.assertIn("not a folder", r.stderr)
        os.symlink(self.cfg, self.tmp / "linkdir2")
        r = self.run_tool("check", str(self.tmp / "linkdir2"), self.put("l", PAIR))
        self.assertEqual(r.returncode, 2)

    def test_listing_symlink_and_fifo(self) -> None:
        self.put_config("mitos-1000", config_text())
        real = self.put("real.txt", PAIR)
        os.symlink(real, self.tmp / "llink.txt")
        r = self.run_tool(
            "check", "--configs", str(self.cfg), "--list", str(self.tmp / "llink.txt")
        )
        self.assertEqual(r.returncode, 2)
        os.mkfifo(self.tmp / "lfifo.txt")
        r = self.run_tool(
            "check", "--configs", str(self.cfg), "--list", str(self.tmp / "lfifo.txt")
        )
        self.assertEqual(r.returncode, 2)
        self.assertIn("not a regular file", r.stderr)

    def test_listing_size_limit_while_reading(self) -> None:
        from unittest import mock

        p = self.tmp / "grows.txt"
        p.write_bytes(b"x" * 100)
        real = os.fstat

        def small(fd: int) -> os.stat_result:
            fields = list(real(fd))
            fields[6] = 1
            return os.stat_result(fields)

        with mock.patch.object(sp.os, "fstat", small), self.assertRaises(sp.InputError):
            sp.read_regular(str(p), 50)

    def test_comments_are_skipped(self) -> None:
        self.put_config("mitos-1000", "# a comment = with equals\n" + config_text())
        self.assertEqual(self.full().returncode, 0)

    def test_unquoted_spaces_kept(self) -> None:
        parsed = sp.parse_config("ALLOW_USERS=sandro test\n", "x")
        self.assertEqual(parsed["ALLOW_USERS"], "sandro test")

    def test_odd_config_name_message(self) -> None:
        self.put_config("mitos-1000", config_text())
        self.put_config("bad name", config_text())
        r = self.full()
        self.assertEqual(r.returncode, 2)
        self.assertIn("not a snapper config name", r.stderr)

    def test_too_many_entries(self) -> None:
        self.put_config("mitos-1000", config_text())
        for i in range(sp.MAX_CONFIGS + 1):
            (self.cfg / f"d{i}").mkdir()
        r = self.run_tool("check", "--configs", str(self.cfg))
        self.assertEqual(r.returncode, 2)
        self.assertIn("more than", r.stderr)

    def test_json_depth_limit_directly(self) -> None:
        with self.assertRaises(sp.InputError) as cm:
            sp.parse_json_list('{"a": ' + "[" * 70 + "]" * 70 + "}", "x")
        self.assertIn("nested deeper", str(cm.exception))

    def test_json_bool_number(self) -> None:
        self.assertIsNone(sp._int(True))

    def test_mitos_name_counts_as_home(self) -> None:
        self.put_config("mitos-1000", config_text({"SUBVOLUME": '"/srv/people/test"'}))
        r = self.full("--json")
        self.assertEqual(json.loads(r.stdout)["verdict"], "yes", r.stdout)

    def test_only_mitos_descriptions_count(self) -> None:
        listing = HEADER + (
            "1  | pre    |       |  | root | number  | zypper install   |\n"
            "2  | post   |     1 |  | root | number  | zypper install   |\n"
        )
        self.assertEqual(self.verdict(listing), "no")
        listing = HEADER + (
            "1  | single |       |  | root | number  | Mitos: before a1 | mitos=a1\n"
            "2  | single |     1 |  | root | number  | Mitos: after a1  | mitos=a1\n"
        )
        self.assertEqual(self.verdict(listing), "no")

    def test_single_snapshots_are_not_pairs(self) -> None:
        listing = HEADER + (
            "1  | single |       |  | root | number  | Mitos: before a1 | mitos=a1\n"
            "2  | post   |     1 |  | root | number  | Mitos: after a1  | mitos=a1\n"
        )
        self.assertEqual(self.verdict(listing), "no")
        listing = HEADER + (
            "1  | pre    |       |  | root | number  | Mitos: before a1 | mitos=a1\n"
            "2  | single |     1 |  | root | number  | Mitos: after a1  | mitos=a1\n"
        )
        self.assertEqual(self.verdict(listing), "no")
        listing = HEADER + (
            "1  | pre    |       |  | root | number  | zypper install   |\n"
            "2  | post   |     1 |  | root | number  | Mitos: after a1  | mitos=a1\n"
        )
        self.assertEqual(self.verdict(listing), "no")

    def test_positional_folder_symlink_message(self) -> None:
        self.put_config("mitos-1000", config_text())
        os.symlink(self.cfg, self.tmp / "linkdir3")
        r = self.run_tool("check", str(self.tmp / "linkdir3"), self.put("l", PAIR))
        self.assertEqual(r.returncode, 2)

    def test_pairs_of_another_config_do_not_count(self) -> None:
        listing = "Config: root\n" + PAIR
        self.assertEqual(self.verdict(listing), "no")

    def test_no_pairs_message(self) -> None:
        listing = HEADER + "1  | single |       |  | root | timeline | timeline |\n"
        r, _ = self.check(listing)
        self.assertIn("no before/after snapshots", r.stdout)

    def test_wrong_command_with_listing(self) -> None:
        self.put_config("mitos-1000", config_text())
        r = self.run_tool("list", "--configs", str(self.cfg), "--list", self.put("l", PAIR))
        self.assertEqual(r.returncode, 2)
        self.assertIn("the command is: check", r.stderr)


if __name__ == "__main__":
    unittest.main()
