#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Tests of tools/privacy_labels.py (D184): privacy labels in uk, en and es from the
finish-args of a Flatpak manifest, from metadata or overrides, and from a list of
finish-args; contradictory flags, --nofilesystem, duplicates, the command line and a
hostile corpus.

Every manifest, metadata file and overrides file is made up here, in a temporary folder.
The real flatpak is never called, and nothing uses the network or root. The manifests of
the repository are only read as text.
"""

from __future__ import annotations

import io
import json
import os
import random
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.dont_write_bytecode = True
TOOLS = Path(__file__).resolve().parent
ROOT = TOOLS.parent
sys.path.insert(0, str(TOOLS))

import privacy_labels as pl  # noqa: E402  (after sys.path.insert above)

TOOL = TOOLS / "privacy_labels.py"
ON = {"VILNA_PRIVACY_LABELS": "1"}


def manifest(*args: str, header: str = "id: org.example.Made.Up\nruntime: org.gnome.Platform\n"):
    body = "".join(f"  - {a}\n" for a in args)
    return header + "finish-args:\n" + body + "modules: []\n"


def ids(report: pl.Report) -> list[str]:
    return [lb.id for lb in report.labels]


def labels_of(*args: str) -> pl.Report:
    return pl.labels_for(pl.parse_args_list(args))


def labels_text(text: str) -> pl.Report:
    return pl.labels_for(pl.parse_text(text)[0])


class Base(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def write(self, name: str, data: str | bytes) -> str:
        path = self.tmp / name
        if isinstance(data, str):
            path.write_text(data, encoding="utf-8")
        else:
            path.write_bytes(data)
        return str(path)

    def run_tool(self, *args: str, stdin: bytes = b"", env: dict | None = None):
        e = dict(os.environ)
        e.pop("VILNA_PRIVACY_LABELS", None)
        e.update(ON if env is None else env)
        r = subprocess.run(
            [sys.executable, str(TOOL), *args],
            input=stdin,
            capture_output=True,
            env=e,
            timeout=60,
            cwd=self.tmp,
        )
        return (
            r.returncode,
            r.stdout.decode("utf-8", "replace"),
            r.stderr.decode("utf-8", "replace"),
        )


# --- labels from finish-args --------------------------------------------------------------


class BasicLabels(unittest.TestCase):
    def test_network(self) -> None:
        self.assertEqual(ids(labels_of("--share=network")), ["network"])

    def test_nothing_is_isolated(self) -> None:
        r = labels_of()
        self.assertEqual(ids(r), ["isolated"])
        self.assertEqual(r.labels[0].level, 0)

    def test_no_network_when_other_permissions(self) -> None:
        self.assertIn("no-network", ids(labels_of("--socket=wayland")))

    def test_no_network_not_claimed_with_session_bus(self) -> None:
        self.assertNotIn("no-network", ids(labels_of("--socket=session-bus")))

    def test_no_network_not_claimed_with_system_bus(self) -> None:
        self.assertNotIn("no-network", ids(labels_of("--socket=system-bus")))

    def test_no_network_not_claimed_with_flatpak_service(self) -> None:
        self.assertNotIn("no-network", ids(labels_of("--talk-name=org.freedesktop.Flatpak")))

    def test_home(self) -> None:
        self.assertIn("home-full", ids(labels_of("--filesystem=home")))

    def test_home_ro(self) -> None:
        got = ids(labels_of("--filesystem=home:ro"))
        self.assertIn("home-read", got)
        self.assertNotIn("home-full", got)

    def test_tilde_is_home(self) -> None:
        self.assertIn("home-full", ids(labels_of("--filesystem=~")))

    def test_home_create_is_write(self) -> None:
        self.assertIn("home-full", ids(labels_of("--filesystem=home:create")))

    def test_host(self) -> None:
        self.assertIn("filesystem-full", ids(labels_of("--filesystem=host")))

    def test_host_ro(self) -> None:
        got = ids(labels_of("--filesystem=host:ro"))
        self.assertIn("filesystem-read", got)
        self.assertNotIn("filesystem-full", got)

    def test_host_hides_home(self) -> None:
        got = ids(labels_of("--filesystem=host", "--filesystem=home"))
        self.assertIn("filesystem-full", got)
        self.assertNotIn("home-full", got)

    def test_home_and_home_ro_later_ro_wins(self) -> None:
        got = ids(labels_of("--filesystem=home", "--filesystem=home:ro"))
        self.assertIn("home-read", got)
        self.assertNotIn("home-full", got)

    def test_home_ro_and_home_later_rw_wins(self) -> None:
        got = ids(labels_of("--filesystem=home:ro", "--filesystem=home"))
        self.assertIn("home-full", got)
        self.assertNotIn("home-read", got)

    def test_home_hides_downloads(self) -> None:
        got = ids(labels_of("--filesystem=home", "--filesystem=xdg-download"))
        self.assertNotIn("downloads-full", got)

    def test_downloads(self) -> None:
        self.assertIn("downloads-full", ids(labels_of("--filesystem=xdg-download")))

    def test_downloads_ro(self) -> None:
        got = ids(labels_of("--filesystem=xdg-download:ro"))
        self.assertIn("downloads-read", got)
        self.assertNotIn("downloads-full", got)

    def test_home_read_and_downloads_write_keeps_downloads(self) -> None:
        got = ids(labels_of("--filesystem=home:ro", "--filesystem=xdg-download"))
        self.assertIn("home-read", got)
        self.assertIn("downloads-full", got)

    def test_user_folder(self) -> None:
        r = labels_of("--filesystem=xdg-documents")
        self.assertIn("folders-full", ids(r))

    def test_user_folder_ro(self) -> None:
        self.assertIn("folders-read", ids(labels_of("--filesystem=~/Projects:ro")))

    def test_user_folder_hidden_by_home(self) -> None:
        self.assertNotIn("folders-full", ids(labels_of("--filesystem=home", "--filesystem=~/x")))

    def test_media_is_system_files(self) -> None:
        self.assertIn("system-files", ids(labels_of("--filesystem=/media")))

    def test_host_os(self) -> None:
        self.assertIn("system-files", ids(labels_of("--filesystem=host-os")))

    def test_dconf_is_settings(self) -> None:
        got = ids(labels_of("--filesystem=xdg-run/dconf", "--filesystem=xdg-config/dconf:ro"))
        self.assertIn("settings", got)
        self.assertNotIn("folders-full", got)
        self.assertNotIn("system-files", got)

    def test_dconf_talk_name(self) -> None:
        self.assertIn("settings", ids(labels_of("--talk-name=ca.desrt.dconf")))

    def test_device_all(self) -> None:
        got = ids(labels_of("--device=all"))
        for want in ("devices", "audio-devices", "system-devices"):
            self.assertIn(want, got)

    def test_device_dri_is_graphics_only(self) -> None:
        got = ids(labels_of("--device=dri"))
        self.assertIn("graphics", got)
        self.assertNotIn("devices", got)

    def test_pulseaudio_microphone(self) -> None:
        self.assertIn("microphone", ids(labels_of("--socket=pulseaudio")))

    def test_ssh_auth(self) -> None:
        self.assertIn("ssh-keys", ids(labels_of("--socket=ssh-auth")))

    def test_gpg_agent(self) -> None:
        self.assertIn("gpg-keys", ids(labels_of("--socket=gpg-agent")))

    def test_pcsc(self) -> None:
        self.assertIn("smart-cards", ids(labels_of("--socket=pcsc")))

    def test_cups(self) -> None:
        self.assertIn("printing", ids(labels_of("--socket=cups")))

    def test_x11_and_fallback(self) -> None:
        self.assertIn("screen", ids(labels_of("--socket=x11")))
        self.assertIn("screen", ids(labels_of("--socket=fallback-x11")))

    def test_wayland_is_display_not_screen(self) -> None:
        got = ids(labels_of("--socket=wayland"))
        self.assertIn("display", got)
        self.assertNotIn("screen", got)

    def test_secrets(self) -> None:
        self.assertIn("keyring", ids(labels_of("--talk-name=org.freedesktop.secrets")))

    def test_flatpak_service_is_host_access(self) -> None:
        r = labels_of("--talk-name=org.freedesktop.Flatpak")
        self.assertIn("host-access", ids(r))
        self.assertEqual(r.max_level, 3)

    def test_other_talk_name(self) -> None:
        self.assertIn("session-service", ids(labels_of("--talk-name=org.example.Thing")))

    def test_system_talk_name(self) -> None:
        self.assertIn("system-service", ids(labels_of("--system-talk-name=org.freedesktop.login1")))

    def test_session_bus_hides_talk_names(self) -> None:
        got = ids(labels_of("--socket=session-bus", "--talk-name=org.example.Thing"))
        self.assertNotIn("session-service", got)

    def test_own_name(self) -> None:
        self.assertIn("owns-name", ids(labels_of("--own-name=org.example.Service")))

    def test_env(self) -> None:
        r = labels_of("--env=FOO=bar")
        self.assertIn("environment", ids(r))
        lb = next(x for x in r.labels if x.id == "environment")
        self.assertEqual(lb.params["names"], "FOO")

    def test_unset_env(self) -> None:
        self.assertNotIn("environment", ids(labels_of("--env=FOO=bar", "--unset-env=FOO")))

    def test_persist(self) -> None:
        self.assertIn("persist", ids(labels_of("--persist=.madeup")))

    def test_ipc(self) -> None:
        self.assertIn("shared-memory", ids(labels_of("--share=ipc")))

    def test_bluetooth(self) -> None:
        self.assertIn("bluetooth", ids(labels_of("--allow=bluetooth")))

    def test_devel(self) -> None:
        self.assertIn("devel", ids(labels_of("--allow=devel")))

    def test_most_serious_first(self) -> None:
        r = labels_of("--share=network", "--device=all", "--filesystem=home", "--socket=wayland")
        levels = [lb.level for lb in r.labels]
        self.assertEqual(levels, sorted(levels, reverse=True))
        self.assertEqual(r.labels[0].id, "home-full")

    def test_duplicates_give_one_label(self) -> None:
        r = labels_of("--share=network", "--share=network", "--share=network")
        self.assertEqual(ids(r), ["network"])


class Contradictions(unittest.TestCase):
    def test_share_then_unshare(self) -> None:
        self.assertNotIn("network", ids(labels_of("--share=network", "--unshare=network")))

    def test_unshare_then_share(self) -> None:
        self.assertIn("network", ids(labels_of("--unshare=network", "--share=network")))

    def test_nofilesystem_home(self) -> None:
        self.assertNotIn("home-full", ids(labels_of("--filesystem=home", "--nofilesystem=home")))

    def test_nofilesystem_then_filesystem(self) -> None:
        self.assertIn("home-full", ids(labels_of("--nofilesystem=home", "--filesystem=home")))

    def test_nofilesystem_with_mode(self) -> None:
        self.assertNotIn("home-full", ids(labels_of("--filesystem=home", "--nofilesystem=home:ro")))

    def test_nosocket(self) -> None:
        self.assertNotIn(
            "microphone", ids(labels_of("--socket=pulseaudio", "--nosocket=pulseaudio"))
        )

    def test_nodevice(self) -> None:
        self.assertNotIn("devices", ids(labels_of("--device=all", "--nodevice=all")))

    def test_disallow(self) -> None:
        self.assertNotIn("bluetooth", ids(labels_of("--allow=bluetooth", "--disallow=bluetooth")))

    def test_no_talk_name(self) -> None:
        got = ids(
            labels_of(
                "--talk-name=org.freedesktop.secrets", "--no-talk-name=org.freedesktop.secrets"
            )
        )
        self.assertNotIn("keyring", got)

    def test_home_ro_then_home_rw(self) -> None:
        got = ids(labels_of("--filesystem=home:ro", "--filesystem=home"))
        self.assertIn("home-full", got)

    def test_home_rw_then_home_ro_last_wins(self) -> None:
        got = ids(labels_of("--filesystem=home", "--filesystem=home:ro"))
        self.assertIn("home-read", got)
        self.assertNotIn("home-full", got)


class UnknownAndMisleading(unittest.TestCase):
    def test_unknown_option(self) -> None:
        r = labels_of("--frobnicate=1")
        self.assertIn("unexplained", ids(r))
        self.assertEqual(r.unexplained, ["--frobnicate=1"])
        self.assertTrue(r.unclear)

    def test_unknown_value(self) -> None:
        r = labels_of("--share=internet")
        self.assertEqual(r.unexplained, ["--share=internet"])

    def test_case_is_not_ignored(self) -> None:
        r = labels_of("--share=Network")
        self.assertTrue(r.unexplained)
        self.assertNotIn("network", ids(r))

    def test_cyrillic_lookalike(self) -> None:
        r = labels_of("--share=netw\u043erk")  # Cyrillic o
        self.assertEqual(len(r.unexplained), 1)
        self.assertNotIn("network", ids(r))

    def test_fullwidth(self) -> None:
        r = labels_of("\uff0d\uff0dshare=network")
        self.assertTrue(r.unexplained)

    def test_zero_width_inside(self) -> None:
        r = labels_of("--share=net\u200bwork")
        self.assertTrue(r.unexplained)

    def test_home_upper(self) -> None:
        r = labels_of("--filesystem=HOME")
        self.assertNotIn("home-full", ids(r))
        self.assertIn("system-files", ids(r))

    def test_no_equals(self) -> None:
        self.assertTrue(labels_of("--share").unexplained)

    def test_other_user_home(self) -> None:
        r = labels_of("--filesystem=~someone")
        self.assertTrue(r.look_closer)

    def test_flatpak_subname(self) -> None:
        r = labels_of("--talk-name=org.freedesktop.Flatpak.Development")
        self.assertTrue(r.look_closer)

    def test_bad_bus_name(self) -> None:
        self.assertTrue(labels_of("--talk-name=not a name").unexplained)

    def test_env_without_value(self) -> None:
        self.assertTrue(labels_of("--env=FOO").unexplained)

    def test_empty_filesystem(self) -> None:
        self.assertTrue(labels_of("--filesystem=").unexplained)

    def test_bad_mode(self) -> None:
        r = labels_of("--filesystem=home:rx")
        self.assertTrue(r.unexplained)
        self.assertNotIn("home-full", ids(r))

    def test_unknown_is_level_2_and_not_isolated(self) -> None:
        r = labels_of("--mystery=1")
        lb = next(x for x in r.labels if x.id == "unexplained")
        self.assertEqual(lb.level, 2)
        self.assertNotIn("isolated", ids(r))


# --- input formats ------------------------------------------------------------------------


class Formats(unittest.TestCase):
    def test_yaml_manifest(self) -> None:
        p, kind = pl.parse_text(manifest("--share=network", "--filesystem=home"))
        self.assertEqual(kind, "manifest")
        self.assertEqual(ids(pl.labels_for(p))[0], "home-full")

    def test_yaml_comments_and_quotes(self) -> None:
        text = (
            "id: org.example.Made.Up\n"
            "finish-args:\n"
            "  # a comment\n"
            '  - "--share=network"  # trailing comment\n'
            "  - '--socket=pulseaudio'\n"
            "\n"
            "  - --filesystem=home # c\n"
            "modules: []\n"
        )
        got = ids(labels_text(text))
        for want in ("network", "microphone", "home-full"):
            self.assertIn(want, got)

    def test_yaml_flow_list(self) -> None:
        text = 'id: org.example.Made.Up\nfinish-args: [--share=network, "--filesystem=home"]\n'
        got = ids(labels_text(text))
        self.assertIn("network", got)
        self.assertIn("home-full", got)

    def test_yaml_zero_indent_items(self) -> None:
        text = "id: org.example.Made.Up\nfinish-args:\n- --share=network\nmodules: []\n"
        self.assertIn("network", ids(labels_text(text)))

    def test_manifest_without_finish_args(self) -> None:
        self.assertEqual(ids(labels_text("id: org.example.Made.Up\nmodules: []\n")), ["isolated"])

    def test_empty_finish_args(self) -> None:
        self.assertEqual(ids(labels_text("id: x\nfinish-args:\nmodules: []\n")), ["isolated"])

    def test_indented_finish_args_of_a_module_not_read(self) -> None:
        text = "id: x\nmodules:\n  - name: m\n    finish-args:\n      - --filesystem=host\n"
        self.assertNotIn("filesystem-full", ids(labels_text(text)))

    def test_json_manifest(self) -> None:
        text = json.dumps({"id": "org.example.Made.Up", "finish-args": ["--share=network"]})
        p, kind = pl.parse_text(text)
        self.assertEqual(kind, "manifest-json")
        self.assertEqual(ids(pl.labels_for(p)), ["network"])

    def test_args_list(self) -> None:
        p, kind = pl.parse_text("# list\n--share=network\n--socket=ssh-auth\n")
        self.assertEqual(kind, "args")
        self.assertIn("ssh-keys", ids(pl.labels_for(p)))

    def test_metadata(self) -> None:
        text = (
            "[Application]\n"
            "name=org.example.Made.Up\n"
            "runtime=org.gnome.Platform/x86_64/50\n"
            "\n"
            "[Context]\n"
            "shared=network;ipc;\n"
            "sockets=wayland;fallback-x11;pulseaudio;\n"
            "devices=dri;\n"
            "filesystems=home;xdg-download:ro;\n"
            "persistent=.madeup;\n"
            "\n"
            "[Session Bus Policy]\n"
            "org.freedesktop.secrets=talk\n"
            "org.example.Seen=see\n"
            "\n"
            "[System Bus Policy]\n"
            "org.freedesktop.login1=talk\n"
            "\n"
            "[Environment]\n"
            "FOO=bar\n"
        )
        p, kind = pl.parse_text(text)
        self.assertEqual(kind, "metadata")
        got = ids(pl.labels_for(p))
        for want in (
            "home-full",
            "keyring",
            "microphone",
            "screen",
            "system-service",
            "network",
            "environment",
            "persist",
            "display",
            "graphics",
        ):
            self.assertIn(want, got)
        self.assertNotIn("session-service", got)  # see is not talk

    def test_metadata_negative_entries(self) -> None:
        text = "[Context]\nshared=!network;\nfilesystems=home;!home;\nsockets=x11;!x11;\n"
        got = ids(labels_text(text))
        self.assertEqual(got, ["isolated"])

    def test_metadata_bus_none(self) -> None:
        text = "[Session Bus Policy]\norg.freedesktop.secrets=none\n"
        self.assertNotIn("keyring", ids(labels_text(text)))

    def test_metadata_bus_own(self) -> None:
        text = "[Session Bus Policy]\norg.example.Service=own\n"
        self.assertIn("owns-name", ids(labels_text(text)))

    def test_metadata_unknown_policy(self) -> None:
        text = "[Session Bus Policy]\norg.example.Service=all\n"
        self.assertTrue(labels_text(text).unexplained)

    def test_metadata_unknown_context_key(self) -> None:
        text = "[Context]\nshared=network;\nnewthing=yes;\n"
        r = labels_text(text)
        self.assertIn("network", ids(r))
        self.assertTrue(r.unexplained)

    def test_metadata_unknown_group(self) -> None:
        text = "[Context]\nshared=network;\n\n[Future Permissions]\nx=y\n"
        self.assertTrue(labels_text(text).unexplained)

    def test_metadata_extension_group_ignored(self) -> None:
        text = "[Context]\nshared=network;\n\n[Extension org.example.Ext]\ndirectory=x\n"
        self.assertFalse(labels_text(text).unexplained)

    def test_repo_manifests_are_read(self) -> None:
        files = sorted(ROOT.glob("thirdparty/*/*.yml")) + sorted(ROOT.glob("gloxi/flatpak/*.yml"))
        read = 0
        for f in files:
            try:
                p, kind = pl.parse_text(pl.decode(f.read_bytes()))
            except pl.InputError:
                continue  # a module list, not a manifest
            if kind == "manifest":
                read += 1
                self.assertFalse(pl.labels_for(p).unexplained, f.name)
        self.assertGreaterEqual(read, 5)


class Overrides(Base):
    def test_override_adds(self) -> None:
        m = self.write("m.yml", manifest("--share=network"))
        o = self.write("o", "[Context]\nfilesystems=home;\n")
        code, out, _ = self.run_tool("labels", m, "--overrides", o, "--json")
        self.assertEqual(code, 0)
        got = [x["id"] for x in json.loads(out)["labels"]]
        self.assertIn("home-full", got)
        self.assertIn("network", got)

    def test_override_removes(self) -> None:
        m = self.write("m.yml", manifest("--share=network", "--filesystem=home"))
        o = self.write("o", "[Context]\nshared=!network;\nfilesystems=!home;\n")
        code, out, _ = self.run_tool("labels", m, "--overrides", o, "--json")
        got = [x["id"] for x in json.loads(out)["labels"]]
        self.assertNotIn("home-full", got)
        self.assertNotIn("network", got)

    def test_override_bus_none(self) -> None:
        m = self.write("m.yml", manifest("--talk-name=org.freedesktop.secrets"))
        o = self.write("o", "[Session Bus Policy]\norg.freedesktop.secrets=none\n")
        _, out, _ = self.run_tool("labels", m, "--overrides", o, "--json")
        self.assertNotIn("keyring", [x["id"] for x in json.loads(out)["labels"]])

    def test_override_not_metadata(self) -> None:
        m = self.write("m.yml", manifest("--share=network"))
        o = self.write("o", manifest("--share=network"))
        code, _, _ = self.run_tool("labels", m, "--overrides", o)
        self.assertEqual(code, 2)


# --- languages and words ------------------------------------------------------------------


class Languages(unittest.TestCase):
    def test_every_label_has_three_languages(self) -> None:
        for label_id, (level, texts, expl) in pl.LABELS.items():
            self.assertIn(level, (0, 1, 2, 3), label_id)
            for lang in pl.LANGS:
                self.assertTrue(texts.get(lang), (label_id, lang))
                self.assertTrue(expl.get(lang), (label_id, lang))
            self.assertNotEqual(texts["uk"], texts["en"], label_id)
            self.assertNotEqual(texts["es"], texts["en"], label_id)
            self.assertRegex(texts["uk"], "[а-яіїєґ]", label_id)

    def test_placeholders_match(self) -> None:
        import re

        for label_id, (_l, _t, expl) in pl.LABELS.items():
            keys = [sorted(re.findall(r"\{(\w+)\}", expl[lang])) for lang in pl.LANGS]
            self.assertEqual(keys[0], keys[1], label_id)
            self.assertEqual(keys[0], keys[2], label_id)

    def test_level_words_differ(self) -> None:
        for lang in pl.LANGS:
            self.assertEqual(len(set(pl.LEVEL_WORDS[lang])), 4)

    def test_render_has_level_number_and_word(self) -> None:
        text = pl.render(labels_of("--filesystem=home"), pl.LANGS)
        self.assertIn("[3 Увага]", text)
        self.assertIn("[3 Warning]", text)
        self.assertIn("[3 Atención]", text)
        for lang in pl.LANGS:
            self.assertIn(f"== {lang} ==", text)

    def test_spec_examples(self) -> None:
        self.assertIn("Бачить усі ваші файли", pl.LABELS["home-full"][1]["uk"])
        self.assertEqual(pl.LABELS["network"][1]["uk"], "Може ходити в інтернет")
        self.assertIn("Може слухати мікрофон", pl.LABELS["microphone"][1]["uk"])
        self.assertEqual(pl.LABELS["unexplained"][1]["uk"], "Не вдалося пояснити")


# --- command line -------------------------------------------------------------------------


class CommandLine(Base):
    def test_flag_off(self) -> None:
        m = self.write("m.yml", manifest("--share=network"))
        code, out, err = self.run_tool("labels", m, env={})
        self.assertEqual(code, 2)
        self.assertIn("switched off", err)
        self.assertEqual(out, "")

    def test_help_without_flag(self) -> None:
        code, out, _ = self.run_tool("--help", env={})
        self.assertEqual(code, 0)
        self.assertIn("labels", out)

    def test_ok(self) -> None:
        m = self.write("m.yml", manifest("--share=network"))
        code, out, _ = self.run_tool("labels", m)
        self.assertEqual(code, 0)
        self.assertIn("Can use the internet", out)

    def test_unclear_exit_1(self) -> None:
        m = self.write("m.yml", manifest("--share=network", "--odd=thing"))
        code, out, err = self.run_tool("labels", m)
        self.assertEqual(code, 1)
        self.assertIn("Could not be explained", out)
        self.assertIn("could not be explained: --odd=thing", err)

    def test_strict(self) -> None:
        m = self.write("m.yml", manifest("--filesystem=home"))
        self.assertEqual(self.run_tool("labels", m)[0], 0)
        self.assertEqual(self.run_tool("labels", m, "--strict")[0], 1)

    def test_stdin(self) -> None:
        code, out, _ = self.run_tool("labels", "-", stdin=manifest("--socket=ssh-auth").encode())
        self.assertEqual(code, 0)
        self.assertIn("SSH", out)

    def test_explain(self) -> None:
        code, out, _ = self.run_tool("explain", "--lang", "uk", "--", "--share=network")
        self.assertEqual(code, 0)
        self.assertIn("Може ходити в інтернет", out)
        self.assertNotIn("== en ==", out)

    def test_option_after_double_dash_is_refused(self) -> None:
        code, _, err = self.run_tool("explain", "--", "--device=all", "--lang", "es")
        self.assertEqual(code, 2)
        self.assertIn("must come before --", err)
        code, out, _ = self.run_tool("explain", "--lang", "es", "--", "--device=all")
        self.assertEqual(code, 0)
        self.assertIn("== es ==", out)

    def test_list(self) -> None:
        code, out, _ = self.run_tool("list", "--json")
        self.assertEqual(code, 0)
        self.assertEqual(len(json.loads(out)["labels"]), len(pl.LABELS))

    def test_json_fields(self) -> None:
        m = self.write("m.yml", manifest("--filesystem=host:ro"))
        code, out, _ = self.run_tool("labels", m, "--json")
        d = json.loads(out)
        self.assertEqual(d["kind"], "manifest")
        lb = d["labels"][0]
        self.assertEqual(lb["level"], 2)
        self.assertEqual(set(lb["text"]), {"uk", "en", "es"})
        self.assertEqual(lb["level_word"]["uk"], "Обережно")

    def test_bad_lang(self) -> None:
        m = self.write("m.yml", manifest())
        self.assertEqual(self.run_tool("labels", m, "--lang", "de")[0], 2)

    def test_unknown_command(self) -> None:
        self.assertEqual(self.run_tool("frobnicate")[0], 2)

    def test_no_file(self) -> None:
        self.assertEqual(self.run_tool("labels")[0], 2)

    def test_missing_file(self) -> None:
        code, _, err = self.run_tool("labels", str(self.tmp / "nope.yml"))
        self.assertEqual(code, 2)
        self.assertIn("does not exist", err)

    def test_directory(self) -> None:
        self.assertEqual(self.run_tool("labels", str(self.tmp))[0], 2)

    def test_symlink_refused(self) -> None:
        m = self.write("m.yml", manifest("--share=network"))
        link = self.tmp / "link.yml"
        link.symlink_to(m)
        self.assertEqual(self.run_tool("labels", str(link))[0], 2)

    def test_fifo_refused(self) -> None:
        fifo = self.tmp / "fifo"
        os.mkfifo(fifo)
        self.assertEqual(self.run_tool("labels", str(fifo))[0], 2)

    def test_writes_nothing(self) -> None:
        m = self.write("m.yml", manifest("--share=network"))
        before = sorted(os.listdir(self.tmp))
        self.run_tool("labels", m)
        self.assertEqual(sorted(os.listdir(self.tmp)), before)

    def test_main_in_process(self) -> None:
        m = self.write("m.yml", manifest("--share=network"))
        old_out, old_err = sys.stdout, sys.stderr
        sys.stdout, sys.stderr = io.StringIO(), io.StringIO()
        try:
            self.assertEqual(pl.main(["labels", m], ON), 0)
            self.assertEqual(pl.main(["labels", m], {}), 2)
        finally:
            sys.stdout, sys.stderr = old_out, old_err


# --- hostile corpus -----------------------------------------------------------------------


class Hostile(Base):
    def assertInputError(self, data: str | bytes, key: str | None = None) -> None:
        path = self.write("h", data)
        code, out, err = self.run_tool("labels", path, "--json")
        self.assertEqual(code, 2, out + err)
        d = json.loads(out)
        if key:
            self.assertEqual(d["input_error"], key)
        self.assertNotIn("Traceback", err)

    def test_nul(self) -> None:
        self.assertInputError(b"finish-args:\n  - --share=net\x00work\n", "nul")

    def test_bom(self) -> None:
        self.assertInputError(b"\xef\xbb\xbffinish-args:\n  - --share=network\n", "bom")

    def test_not_utf8(self) -> None:
        self.assertInputError(b"finish-args:\n  - --share=\xff\n", "bad_utf8")

    def test_too_big(self) -> None:
        self.assertInputError(b"#" + b"a" * 100 + b"\n" + b"--share=network\n" * 70000, "too_big")

    def test_long_line(self) -> None:
        self.assertInputError("--share=" + "a" * 9000 + "\n", "long_line")

    def test_long_value_within_line_limit_is_shortened(self) -> None:
        path = self.write("h", "--odd=" + "a." * 3000 + "b\n")
        code, out, _ = self.run_tool("labels", path)
        self.assertEqual(code, 1)
        self.assertLess(max(len(x) for x in out.splitlines()), 400)

    def test_too_many_args(self) -> None:
        self.assertInputError("--share=ipc\n" * 5001, "too_many_args")

    def test_deep_json(self) -> None:
        self.assertInputError("{" + '"a":{' * 40 + "}" * 41, "deep")

    def test_deep_json_array(self) -> None:
        self.assertInputError('{"finish-args": ' + "[" * 100 + "]" * 100 + "}", "deep")

    def test_brackets_in_strings_do_not_count(self) -> None:
        text = json.dumps({"id": "[" * 100, "finish-args": ["--share=network"]})
        self.assertIn("network", ids(labels_text(text)))

    def test_bad_json(self) -> None:
        self.assertInputError('{"finish-args": [', "bad_json")

    def test_json_duplicate_key(self) -> None:
        self.assertInputError(
            '{"finish-args": [], "finish-args": ["--filesystem=host"]}', "json_duplicate"
        )

    def test_json_args_not_strings(self) -> None:
        self.assertInputError('{"finish-args": [1]}', "json_args")

    def test_json_args_not_list(self) -> None:
        self.assertInputError('{"finish-args": "--share=network"}', "json_args")

    def test_yaml_duplicate_finish_args(self) -> None:
        self.assertInputError(
            "finish-args:\n  - --share=ipc\nfinish-args:\n  - --filesystem=host\n",
            "duplicate_finish",
        )

    def test_yaml_anchor(self) -> None:
        self.assertInputError("finish-args:\n  - &a --share=network\n", "yaml_feature")

    def test_yaml_alias(self) -> None:
        self.assertInputError("finish-args:\n  - *a\n", "yaml_feature")

    def test_yaml_nested(self) -> None:
        self.assertInputError("finish-args:\n  - [--share=network]\n", "nested_item")

    def test_yaml_nested_indent(self) -> None:
        self.assertInputError(
            "finish-args:\n  - --share=network\n    - --filesystem=host\n", "nested_item"
        )

    def test_yaml_mapping_item(self) -> None:
        self.assertInputError("finish-args:\n  - key: value\n", "nested_item")

    def test_yaml_unterminated_quote(self) -> None:
        self.assertInputError('finish-args:\n  - "--share=network\n', "unterminated")

    def test_yaml_tabs(self) -> None:
        self.assertInputError("finish-args:\n\t- --share=network\n", "tabs")

    def test_yaml_block_scalar(self) -> None:
        self.assertInputError("finish-args: |\n  --share=network\n", "block_scalar")

    def test_yaml_scalar_not_list(self) -> None:
        self.assertInputError("finish-args: --share=network\n", "args_not_list")

    def test_keyfile_duplicate_group(self) -> None:
        self.assertInputError(
            "[Context]\nshared=ipc;\n[Context]\nshared=network;\n", "duplicate_group"
        )

    def test_keyfile_duplicate_key(self) -> None:
        self.assertInputError("[Context]\nshared=ipc;\nshared=network;\n", "duplicate_key")

    def test_keyfile_garbage_line(self) -> None:
        self.assertInputError("[Context]\nshared network\n", "keyfile_line")

    def test_keyfile_no_group(self) -> None:
        self.assertInputError("shared=network;\n", "unknown_format")

    def test_keyfile_broken_header(self) -> None:
        self.assertInputError("[Context\nshared=network;\n", "unknown_format")

    def test_unknown_format(self) -> None:
        self.assertInputError("hello world\n", "unknown_format")

    def test_binary_garbage(self) -> None:
        self.assertInputError(bytes(range(1, 256)) * 4)

    def test_control_and_bidi_in_output(self) -> None:
        path = self.write("h", "--bad=\u202e\x1b[31mred\n")
        code, out, err = self.run_tool("labels", path)
        self.assertEqual(code, 1)
        for s in (out, err):
            self.assertNotIn("\u202e", s)
            self.assertNotIn("\x1b", s)
        self.assertIn("\\u202e", err)

    def test_quotes_in_unknown(self) -> None:
        path = self.write("h", '--odd="a b"\n')
        code, out, _ = self.run_tool("labels", path, "--json")
        self.assertEqual(code, 1)
        self.assertEqual(json.loads(out)["unexplained"], ['--odd="a b"'])

    def test_crlf(self) -> None:
        path = self.write("h", manifest("--share=network").replace("\n", "\r\n"))
        code, out, _ = self.run_tool("labels", path, "--json")
        self.assertEqual(code, 0)
        self.assertEqual([x["id"] for x in json.loads(out)["labels"]], ["network"])

    def test_many_unknown(self) -> None:
        path = self.write("h", "".join(f"--odd{i}=x\n" for i in range(4000)))
        code, out, _ = self.run_tool("labels", path, "--json")
        self.assertEqual(code, 1)
        self.assertLessEqual(len(json.loads(out)["unexplained"]), pl.MAX_LABELS)

    def test_random_bytes_never_crash(self) -> None:
        rnd = random.Random(184)
        pieces = [
            b"finish-args:",
            b"  - ",
            b"--share=network",
            b"[Context]",
            b"shared=",
            b";",
            b"!",
            b'"',
            b"'",
            b"{",
            b"}",
            b"[",
            b"]",
            b"=",
            b"#",
            b"\n",
            b"\t",
            b"--filesystem=home:ro",
            b"--socket=pulseaudio",
            "\u043e".encode(),
            b"\\",
            b",",
            b":",
        ]
        for i in range(300):
            data = b"".join(rnd.choice(pieces) for _ in range(rnd.randint(0, 40)))
            path = self.write(f"r{i}", data)
            code, out, err = self.run_tool("labels", path, "--json")
            self.assertIn(code, (0, 1, 2), data)
            self.assertNotIn("Traceback", err)
            json.loads(out)

    def test_random_args_never_crash(self) -> None:
        rnd = random.Random(7)
        opts = [
            "--share",
            "--socket",
            "--filesystem",
            "--nofilesystem",
            "--talk-name",
            "--env",
            "--device",
            "--own-name",
            "--persist",
            "--x",
            "x",
            "--system-own-name",
        ]
        vals = ["network", "home", "home:ro", "", "all", "a.b", "=x", "!", "~u", "host"]
        for _ in range(300):
            args = [f"{rnd.choice(opts)}={rnd.choice(vals)}" for _ in range(rnd.randint(0, 12))]
            r = labels_of(*args)
            levels = [lb.level for lb in r.labels]
            self.assertEqual(levels, sorted(levels, reverse=True))
            self.assertTrue(r.labels)


class GettextMessages(Base):
    def test_messages_are_english(self) -> None:
        for text in pl.M.values():
            self.assertTrue(text.isascii(), text)


if __name__ == "__main__":
    unittest.main()
