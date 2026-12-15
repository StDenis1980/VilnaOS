#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Tests of tools/agent_client_config.py and of docs/agents/connect*.md.

Every path, folder and name here is made up. The check command is run against a fake
bridge (a small Python script in a temporary folder), never against a real one, and
nothing reaches the network. Run: python3 tools/test_agent_client_config.py
"""

from __future__ import annotations

import contextlib
import io
import json
import os
import re
import subprocess
import sys
import tempfile
import tomllib
import unittest
from pathlib import Path
from typing import ClassVar

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(HERE))

import agent_client_config as acc

LANGS = (
    "uk", "en", "es", "pl", "de", "fr", "it", "ro",
    "cs", "lt", "ca", "ca@valencia", "gl", "eu", "pt",
)  # fmt: skip
# Made-up folder names, one per language, as a person might name the folder of the bridge.
FOLDERS = {
    "uk": "Програми агентів",
    "en": "Agent programs",
    "es": "Programas de agentes",
    "pl": "Programy agentów",
    "de": "Agenten-Programme für Größe",
    "fr": "Programmes d'agents",
    "it": "Programmi degli agenti",
    "ro": "Programe pentru agenți",
    "cs": "Programy agentů",
    "lt": "Agentų programos",
    "ca": "Programes d'agents",
    "ca@valencia": "Programes d'agents (valencià)",
    "gl": "Programas de axentes",
    "eu": "Agenteen programak",
    "pt": "Programas de agentes çãó",
}
# Paths that break naive quoting.
HARD = [
    "/opt/Vilna Tools/vilna-agent-bridge",
    '/opt/a "quoted" dir/vilna-agent-bridge',
    "/opt/back\\slash/vilna-agent-bridge",
    "/opt/$(touch PWNED)/vilna-agent-bridge",
    "/opt/\u0060touch PWNED\u0060/vilna-agent-bridge",
    "/opt/it's/vilna-agent-bridge",
    "/opt/emoji \U0001f916/vilna-agent-bridge",
    "/opt/#hash: colon {brace} [bracket]/vilna-agent-bridge",
    "/opt/tab-less but ünïcødé/vilna-agent-bridge",
]
SECRET_WORDS = re.compile(r"token|secret|password|passwd|api[_-]?key|bearer|auth", re.IGNORECASE)


def run_main(*args: str) -> tuple[int, str, str]:
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        code = acc.main(list(args))
    return code, out.getvalue(), err.getvalue()


# --- a strict reader for the YAML the tool writes (stdlib has no YAML) ----------------------

YAML_ESCAPES = {'"': '"', "\\": "\\", "n": "\n", "t": "\t", "/": "/"}


def yaml_scalar(text: str) -> object:
    text = text.strip()
    if text == "true":
        return True
    if text == "{}":
        return {}
    if re.fullmatch(r"[0-9]+", text):
        return int(text)
    if text.startswith("[") and text.endswith("]"):
        inner = text[1:-1].strip()
        items, i = [], 0
        while i < len(inner):
            value, i = yaml_quoted(inner, i)
            items.append(value)
            rest = inner[i:].lstrip()
            i = len(inner) - len(rest)
            if rest.startswith(","):
                i += 1
                i += len(inner[i:]) - len(inner[i:].lstrip())
        return items
    value, end = yaml_quoted(text, 0)
    assert end == len(text), text
    return value


def yaml_quoted(text: str, i: int) -> tuple[str, int]:
    assert text[i] == '"', text[i:]
    out, i = [], i + 1
    while text[i] != '"':
        ch = text[i]
        assert ch >= " " and ord(ch) < 0x7F, repr(ch)  # the writer escapes everything else
        if ch == "\\":
            kind = text[i + 1]
            if kind == "u":
                out.append(chr(int(text[i + 2 : i + 6], 16)))
                i += 6
                continue
            if kind == "U":
                out.append(chr(int(text[i + 2 : i + 10], 16)))
                i += 10
                continue
            out.append(YAML_ESCAPES[kind])
            i += 2
            continue
        out.append(ch)
        i += 1
    return "".join(out), i + 1


def read_yaml(text: str) -> dict:
    root: dict = {}
    stack: list[tuple[int, dict]] = [(-1, root)]
    for line in text.splitlines():
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        indent = len(line) - len(line.lstrip(" "))
        key, sep, value = line.strip().partition(":")
        assert sep and re.fullmatch(r"[a-z][a-z0-9-]*", key), line
        while stack[-1][0] >= indent:
            stack.pop()
        parent = stack[-1][1]
        assert key not in parent, f"duplicate {key}"
        if value.strip():
            parent[key] = yaml_scalar(value)
        else:
            parent[key] = {}
            stack.append((indent, parent[key]))
    return root


# --- the tests ---------------------------------------------------------------------------------


def parsed(client: str, bridge: str, socket: str | None = None) -> tuple[str, list[str], dict]:
    """(command, args, env) of the server, read back from the printed snippet."""
    text = acc.render(client, "vilna", bridge, socket)
    if client in ("claude-desktop", "cursor"):
        server = json.loads(text)["mcpServers"]["vilna"]
        return server["command"], server["args"], server["env"]
    if client == "universal":
        data = json.loads(text)
        return data["command"], data["args"], data["env"]
    if client == "goose":
        ext = read_yaml(text)["extensions"]["vilna"]
        return ext["cmd"], ext["args"], ext["envs"]
    server = tomllib.loads(text)["mcp_servers"]["vilna"]
    return server["command"], server["args"], server["env"]


FORMATS = ("claude-desktop", "cursor", "goose", "codex", "universal")


class Formats(unittest.TestCase):
    def test_every_format_is_valid_and_reads_back(self):
        for client in FORMATS:
            with self.subTest(client):
                command, args, env = parsed(client, "/usr/libexec/vilna-agent-bridge")
                self.assertEqual(command, "/usr/libexec/vilna-agent-bridge")
                self.assertEqual(args, [])
                self.assertEqual(env, {})

    def test_hard_paths_are_escaped_in_every_format(self):
        for path in HARD:
            for client in FORMATS:
                with self.subTest(client=client, path=path):
                    command, args, _env = parsed(client, path, socket=path + ".sock")
                    self.assertEqual(command, path)
                    self.assertEqual(args, ["--socket", path + ".sock"])

    def test_fifteen_languages(self):
        self.assertEqual(set(FOLDERS), set(LANGS))
        for lang in LANGS:
            path = f"/opt/{FOLDERS[lang]}/vilna-agent-bridge"
            for client in FORMATS:
                with self.subTest(lang=lang, client=client):
                    self.assertEqual(parsed(client, path)[0], path)

    def test_cursor_has_type_stdio_and_goose_the_documented_keys(self):
        server = json.loads(acc.render("cursor", "vilna", "/opt/b"))["mcpServers"]["vilna"]
        self.assertEqual(server["type"], "stdio")
        ext = read_yaml(acc.render("goose", "vilna", "/opt/b"))["extensions"]["vilna"]
        self.assertEqual(sorted(ext), ["args", "cmd", "enabled", "envs", "name", "timeout", "type"])
        self.assertEqual((ext["type"], ext["enabled"]), ("stdio", True))

    def test_no_secrets_ever(self):
        for client in (*FORMATS, "check"):
            with self.subTest(client):
                text = acc.render(client, "vilna", "/opt/vilna-agent-bridge")
                self.assertIsNone(SECRET_WORDS.search(text), text)
                self.assertNotIn("/home/", text)

    def test_every_client_names_its_source_and_date(self):
        for key, client in acc.CLIENTS.items():
            with self.subTest(key):
                self.assertTrue(client.source.startswith("https://"))
                self.assertTrue(client.unconfirmed)
        self.assertRegex(acc.CHECKED, r"^\d{4}-\d{2}-\d{2}$")


class CheckCommand(unittest.TestCase):
    """The printed check command, run with sh against a fake bridge in a folder with spaces."""

    FAKE = (
        "#!{python}\n"
        "import json, sys\n"
        "if sys.argv[1:] == ['--version']:\n"
        "    print('vilna-agent-bridge 0.0-fake'); sys.exit(0)\n"
        "for line in sys.stdin:\n"
        "    msg = json.loads(line)\n"
        "    if 'id' in msg:\n"
        "        res = {{'tools': [{{'name': 'fake'}}]}}\n"
        "        res = res if msg['method'] == 'tools/list' else {{}}\n"
        "        print(json.dumps({{'jsonrpc': '2.0', 'id': msg['id'], 'result': res, "
        "'argv': sys.argv[1:], 'method': msg['method']}}))\n"
    )

    def test_the_check_runs_against_a_fake_bridge(self):
        for name in ("plain", "with space", "it's $(x) \u0060y\u0060", "Програми агентів"):
            with self.subTest(name), tempfile.TemporaryDirectory() as tmp:
                folder = Path(tmp) / name
                folder.mkdir()
                bridge = folder / "vilna-agent-bridge"
                bridge.write_text(self.FAKE.format(python=sys.executable), encoding="utf-8")
                bridge.chmod(0o755)
                script = acc.render("check", "vilna", str(bridge), "/tmp/fake.sock")
                done = subprocess.run(
                    ["sh", "-c", script],
                    capture_output=True,
                    text=True,
                    timeout=60,
                    check=False,
                    cwd=tmp,
                    env={**os.environ, "LC_ALL": "C.UTF-8"},
                )
                self.assertEqual(done.returncode, 0, done.stderr)
                lines = done.stdout.splitlines()
                self.assertEqual(lines[0], "vilna-agent-bridge 0.0-fake")
                answers = [json.loads(line) for line in lines[1:]]
                self.assertEqual([a["method"] for a in answers], ["initialize", "tools/list"])
                self.assertEqual(answers[1]["result"]["tools"][0]["name"], "fake")
                self.assertEqual(answers[1]["argv"], ["--socket", "/tmp/fake.sock"])
                self.assertFalse((Path(tmp) / "PWNED").exists())
                self.assertFalse((Path(tmp) / "x").exists())

    def test_the_messages_are_mcp(self):
        init, ready, listing = (json.loads(m) for m in acc.check_messages())
        self.assertEqual(init["method"], "initialize")
        self.assertEqual(init["params"]["protocolVersion"], acc.MCP_VERSION)
        self.assertNotIn("id", ready)
        self.assertEqual(listing["method"], "tools/list")


class Calls(unittest.TestCase):
    def test_refused_paths(self):
        bad = [
            "",
            "vilna-agent-bridge",
            "./b",
            "/opt/../etc/b",
            "/opt/a\nb",
            "/opt/\u202eb",
            "/" + "a" * 5000,
        ]
        for path in bad:
            with self.subTest(path=path[:20]):
                code, out, _err = run_main("cursor", "--bridge", path)
                self.assertEqual(code, 2)
                self.assertEqual(out, "")
        with self.assertRaises(acc.Refused):
            acc.check_path("/opt/a\x00b", "--bridge")
        self.assertEqual(run_main("cursor", "--bridge", "/opt/b", "--socket", "rel")[0], 2)

    def test_names_and_clients(self):
        self.assertEqual(run_main("cursor", "--bridge", "/opt/b", "--name", "Vilna OS")[0], 2)
        self.assertEqual(run_main("cursor", "--bridge", "/opt/b", "--name", "my-vilna")[0], 0)
        self.assertEqual(run_main("vscode", "--bridge", "/opt/b")[0], 2)
        self.assertEqual(run_main("cursor")[0], 2)
        self.assertEqual(run_main("--help")[0], 0)

    def test_stdout_is_only_the_snippet_and_stderr_has_the_notes(self):
        code, out, err = run_main("claude-desktop", "--bridge", "/nonexistent/vilna-agent-bridge")
        self.assertEqual(code, 0)
        json.loads(out)
        self.assertIn(acc.CLIENTS["claude-desktop"].source, err)
        self.assertIn(acc.CHECKED, err)
        self.assertIn("not confirmed: no executable file", err)
        code, _out, err = run_main("cursor", "--bridge", "/home/someone/bin/vilna-agent-bridge")
        self.assertIn("home folder", err)


class Docs(unittest.TestCase):
    FILES: ClassVar[dict[str, str]] = {
        "en": "connect.md",
        "uk": "connect.uk.md",
        "es": "connect.es.md",
    }

    @classmethod
    def setUpClass(cls) -> None:
        folder = ROOT / "docs" / "agents"
        cls.text = {k: (folder / v).read_text(encoding="utf-8") for k, v in cls.FILES.items()}

    @staticmethod
    def code_blocks(text: str) -> list[str]:
        return re.findall(
            r"^\u0060\u0060\u0060[a-z]*\n(.*?)^\u0060\u0060\u0060$", text, re.MULTILINE | re.DOTALL
        )

    def test_same_structure_and_commands_in_three_languages(self):
        heads = {k: re.findall(r"^(#+) ", t, re.MULTILINE) for k, t in self.text.items()}
        self.assertEqual(heads["uk"], heads["en"])
        self.assertEqual(heads["es"], heads["en"])
        blocks = {k: self.code_blocks(t) for k, t in self.text.items()}
        self.assertTrue(blocks["en"])
        self.assertEqual(blocks["uk"], blocks["en"])
        self.assertEqual(blocks["es"], blocks["en"])

    def test_language_links_are_mutual(self):
        for lang, text in self.text.items():
            for other, name in self.FILES.items():
                if other != lang:
                    self.assertIn(f"]({name})", text, lang)

    def test_commands_in_the_guide_work(self):
        for line in self.code_blocks(self.text["en"])[1].splitlines():
            parts = line.split()
            code, out, _err = run_main(*parts[2:])
            self.assertEqual((code, bool(out)), (0, True), line)

    def test_no_promises_the_adr_does_not_give(self):
        for lang, text in self.text.items():
            with self.subTest(lang):
                self.assertIsNone(
                    re.search(r"token[^,.]*(needed|потрібен|necesita)", text, re.IGNORECASE)
                )
        self.assertIn("Observer profile only", self.text["en"])
        self.assertIn("Лише профіль «Спостерігач»", self.text["uk"])
        self.assertIn("Solo el perfil Observador", self.text["es"])
        self.assertIn('Not "your data is safe"', self.text["en"])


if __name__ == "__main__":
    unittest.main()
