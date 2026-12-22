#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Unit and hostile tests for ``tools/check_help_parity.py``."""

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

TOOLS_DIR = Path(__file__).resolve().parent
if str(TOOLS_DIR) not in sys.path:
    sys.path.insert(0, str(TOOLS_DIR))

import check_help_parity as chp  # noqa: E402

SPDX = "<!-- SPDX-License-Identifier: GPL-3.0-or-later -->\n"


def _write(path: Path, text: str | bytes) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    if isinstance(text, bytes):
        path.write_bytes(text)
    else:
        path.write_text(text, encoding="utf-8")
    return path


def _make_aligned_repo(root: Path) -> None:
    """Create a minimal synthetic VilnaOS repo with aligned help docs and specs."""
    _write(
        root / "gloxi" / "pyproject.toml",
        '[project]\nname = "gloxi"\n[project.scripts]\ngloxi = "gloxi.cli:main"\n',
    )
    _write(
        root / "gloxi" / "src" / "gloxi" / "cli.py",
        (
            "import argparse\n"
            "def main():\n"
            "    p = argparse.ArgumentParser()\n"
            "    sub = p.add_subparsers()\n"
            '    sub.add_parser("check")\n'
            '    sub.add_parser("chat")\n'
        ),
    )
    _write(
        root / "debapps" / "pyproject.toml",
        '[project]\nname = "vilna-deb"\n[project.scripts]\nvilna-deb = "vilna_deb.cli:main"\n',
    )
    _write(
        root / "debapps" / "src" / "vilna_deb" / "cli.py",
        (
            "import argparse\n"
            "def main():\n"
            "    p = argparse.ArgumentParser()\n"
            "    sub = p.add_subparsers()\n"
            '    sub.add_parser("open")\n'
            '    sub.add_parser("remove")\n'
        ),
    )
    _write(
        root / "obs" / "packages" / "patterns-vilna" / "patterns-vilna.spec",
        (
            "Name: patterns-vilna\n"
            "Requires: gloxi\n"
            "Requires: sandro\n"
            "Requires: vilna-deb\n"
            "Requires: xdg-user-dirs-gtk\n"
            "install -m 0755 foo %{buildroot}%{_bindir}/gloxi\n"
            "%{_unitdir}/vilna-deb-update.timer\n"
        ),
    )
    _write(
        root / "obs" / "images" / "Vilna" / "Vilna.kiwi",
        '<?xml version="1.0"?><image><packages><package name="flatpak"/></packages></image>\n',
    )
    _write(
        root / "image" / "packages.yaml",
        "vilna:\n  packages:\n    - {name: sandro-dialog, status: obs}\n",
    )
    _write(
        root / "obs" / "packages" / "vilna-software-picks" / "picks.toml",
        ('[[app]]\nid = "com.heroicgameslauncher.hgl"\n[[app]]\nid = "net.lutris.Lutris"\n'),
    )
    _write(
        root / "obs" / "packages" / "vilna-store-content" / "showcase.toml",
        (
            '[[slot]]\napp = "com.valvesoftware.Steam"\n'
            '[[slot]]\napp = "com.heroicgameslauncher.hgl"\n'
        ),
    )
    _write(
        root / "obs" / "packages" / "vilna-flatpak-defaults" / "flatpaks.list",
        "# comment\norg.mozilla.firefox\n",
    )
    _write(root / "docs" / "extra.md", SPDX + "# Extra\n\nDetails.\n")

    en = (
        SPDX
        + "# Vilna Help\n\n"
        + "Intro.\n\n"
        + "## Offline?\n\n"
        + "Run `gloxi check`. Files stay in `~/Documents`.\n\n"
        + "## Deb files?\n\n"
        + "Use `vilna-deb` or `vilna-deb remove` for `.deb`.\n\n"
        + "## Games?\n\n"
        + "Steam is in the Store. Vilna offers Heroic Games Launcher. "
        + "Lutris is also in the Store.\n"
    )
    uk = (
        SPDX
        + "# Довідка Vilna\n\n"
        + "Вступ.\n\n"
        + "## Без інтернету?\n\n"
        + "Запустіть `gloxi check`. Файли у `~/Documents`.\n\n"
        + "## Файли .deb?\n\n"
        + "Використайте `vilna-deb` або `vilna-deb remove` для `.deb`.\n\n"
        + "## Ігри?\n\n"
        + "Steam є в Крамниці. Vilna пропонує Heroic Games Launcher. Lutris теж є в Крамниці.\n"
    )
    es = (
        SPDX
        + "# Ayuda de Vilna\n\n"
        + "Intro.\n\n"
        + "## ¿Sin internet?\n\n"
        + "Ejecuta `gloxi check`. Archivos en `~/Documents`.\n\n"
        + "## ¿Archivos .deb?\n\n"
        + "Usa `vilna-deb` o `vilna-deb remove` para `.deb`.\n\n"
        + "## ¿Juegos?\n\n"
        + "Steam está en la Tienda. Vilna ofrece Heroic Games Launcher. "
        + "Lutris también está en la Tienda.\n"
    )
    _write(root / "docs" / "help-vilna.md", en)
    _write(root / "docs" / "help-vilna.uk.md", uk)
    _write(root / "docs" / "help-vilna.es.md", es)


class TestFeatureFlagAndCli(unittest.TestCase):
    def test_enabled_flag_values(self) -> None:
        for truthy in ("1", "true", "TRUE", "yes", "Yes", "on", " on "):
            self.assertTrue(chp.enabled({chp.ENV_FLAG: truthy}), truthy)
        for falsy in ("", "0", "false", "no", "off", "2"):
            self.assertFalse(chp.enabled({chp.ENV_FLAG: falsy}), falsy)
        self.assertFalse(chp.enabled({}))

    def test_cli_aligned_repo_exits_zero(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _make_aligned_repo(root)
            out = io.StringIO()
            with (
                mock.patch.dict(os.environ, {chp.ENV_FLAG: "1"}, clear=False),
                contextlib.redirect_stdout(out),
            ):
                code = chp.main(["--root", str(root)])
            self.assertEqual(0, code)
            self.assertIn("ok", out.getvalue())

    def test_cli_advisory_vs_enforced_exit_codes(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _make_aligned_repo(root)
            (root / "docs" / "help-vilna.uk.md").unlink()

            env_off = {k: v for k, v in os.environ.items() if k != chp.ENV_FLAG}
            out_adv = io.StringIO()
            with (
                mock.patch.dict(os.environ, env_off, clear=True),
                contextlib.redirect_stdout(out_adv),
            ):
                code_adv = chp.main(["--root", str(root)])
            self.assertEqual(0, code_adv)
            self.assertIn("advisory mode", out_adv.getvalue())
            self.assertIn(chp.ENV_FLAG, out_adv.getvalue())

            out_env = io.StringIO()
            with (
                mock.patch.dict(os.environ, {chp.ENV_FLAG: "1"}, clear=False),
                contextlib.redirect_stdout(out_env),
            ):
                code_env = chp.main(["--root", str(root)])
            self.assertEqual(1, code_env)
            self.assertIn("unreadable-help-doc", out_env.getvalue())

            out_cli = io.StringIO()
            with (
                mock.patch.dict(os.environ, env_off, clear=True),
                contextlib.redirect_stdout(out_cli),
            ):
                code_cli = chp.main(["--root", str(root), "--enforce"])
            self.assertEqual(1, code_cli)

    def test_cli_json_output(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _make_aligned_repo(root)
            (root / "docs" / "help-vilna.es.md").unlink()
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                code = chp.main(["--root", str(root), "--enforce", "--json"])
            self.assertEqual(1, code)
            data = json.loads(out.getvalue())
            self.assertTrue(data["enforced"])
            self.assertEqual(chp.ENV_FLAG, data["flag"])
            self.assertGreaterEqual(data["count"], 1)
            self.assertEqual("unreadable-help-doc", data["findings"][0]["code"])

    def test_cli_bad_arguments_exit_two(self) -> None:
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            self.assertEqual(2, chp.main(["--no-such-option"]))
            self.assertEqual(2, chp.main(["--root", "/nonexistent/vilna/path/xyz"]))
            self.assertEqual(2, chp.main(["--root", "bad\x00path"]))

        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            self.assertEqual(0, chp.main(["--help"]))


class TestStructuralParity(unittest.TestCase):
    def test_section_count_mismatch_and_topic_detection(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _make_aligned_repo(root)
            uk = root / "docs" / "help-vilna.uk.md"
            uk.write_text(
                uk.read_text(encoding="utf-8")
                + "\n## Чи знає Gloxi погоду?\n\nПогоду бере з Open-Meteo.\n",
                encoding="utf-8",
            )
            codes = [f.code for f in chp.check_repo(root)]
            self.assertIn("section-count-mismatch", codes)
            self.assertIn("extra-section", codes)

    def test_heading_level_sequence_mismatch(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _make_aligned_repo(root)
            es = root / "docs" / "help-vilna.es.md"
            es.write_text(
                es.read_text(encoding="utf-8") + "\n### Detalle extra\n\nTexto.\n",
                encoding="utf-8",
            )
            codes = [f.code for f in chp.check_repo(root)]
            self.assertIn("heading-level-mismatch", codes)

    def test_headings_inside_fenced_code_blocks_are_ignored(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _make_aligned_repo(root)
            en = root / "docs" / "help-vilna.md"
            en.write_text(
                en.read_text(encoding="utf-8")
                + "\n```sh\n# not a heading\n## also not a heading\n```\n",
                encoding="utf-8",
            )
            self.assertEqual([], chp.check_repo(root))

    def test_missing_spdx_empty_section_and_title_count(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _make_aligned_repo(root)
            en = root / "docs" / "help-vilna.md"
            en.write_text(
                "# Title 1\n\n# Title 2\n\n## Empty\n\n## Next\n\nBody.\n",
                encoding="utf-8",
            )
            codes = {f.code for f in chp.check_repo(root)}
            self.assertIn("missing-spdx", codes)
            self.assertIn("title-count", codes)
            self.assertIn("empty-section", codes)

    def test_code_token_parity_catches_missing_and_extra_tokens(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _make_aligned_repo(root)
            uk = root / "docs" / "help-vilna.uk.md"
            text = uk.read_text(encoding="utf-8").replace("`gloxi check`", "`gloxi chat`")
            uk.write_text(text, encoding="utf-8")
            codes = {f.code for f in chp.check_repo(root)}
            self.assertIn("missing-code-token", codes)
            self.assertIn("extra-code-token", codes)


class TestReferenceChecks(unittest.TestCase):
    def test_unknown_command_and_unknown_subcommand(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _make_aligned_repo(root)
            for name in ("help-vilna.md", "help-vilna.uk.md", "help-vilna.es.md"):
                p = root / "docs" / name
                p.write_text(
                    p.read_text(encoding="utf-8")
                    + "\nRun `phantom-cmd` and `gloxi nonexistent`.\n",
                    encoding="utf-8",
                )
            codes = {f.code for f in chp.check_repo(root)}
            self.assertIn("unknown-command", codes)
            self.assertIn("unknown-subcommand", codes)

    def test_paths_links_units_flatpak_and_apps(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _make_aligned_repo(root)
            valid_extra = (
                "\nSee [extra](extra.md) and [web](https://example.invalid), "
                "path `docs/extra.md`, bin `/usr/bin/gloxi`, "
                "unit `vilna-deb-update.timer`, app `org.mozilla.firefox`.\n"
            )
            for name in ("help-vilna.md", "help-vilna.uk.md", "help-vilna.es.md"):
                p = root / "docs" / name
                p.write_text(p.read_text(encoding="utf-8") + valid_extra, encoding="utf-8")
            self.assertEqual([], chp.check_repo(root))

            bad_extra = (
                "\nBad `~/SecretVault`, `/etc/fake-vilna.conf`, "
                "`docs/missing.md`, [nope](missing.md), "
                "`org.example.NoSuchApp`, `vilna-ghost.service`, "
                "vilna-phantom, and GhostApp is in the Store.\n"
            )
            for name in ("help-vilna.md", "help-vilna.uk.md", "help-vilna.es.md"):
                p = root / "docs" / name
                p.write_text(p.read_text(encoding="utf-8") + bad_extra, encoding="utf-8")
            codes = {f.code for f in chp.check_repo(root)}
            self.assertIn("unknown-home-path", codes)
            self.assertIn("unknown-system-path", codes)
            self.assertIn("missing-repo-path", codes)
            self.assertIn("broken-link", codes)
            self.assertIn("unknown-flatpak-id", codes)
            self.assertIn("unknown-unit", codes)
            self.assertIn("unknown-vilna-component", codes)
            self.assertIn("unknown-app-name", codes)


class TestHostileInputs(unittest.TestCase):
    def test_symlink_outside_repo_is_rejected_without_opening(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "repo"
            outside = Path(tmp) / "outside"
            outside.mkdir()
            canary = outside / "secret.md"
            canary.write_text("CANARY\n", encoding="utf-8")
            _make_aligned_repo(root)
            target = root / "docs" / "help-vilna.md"
            target.unlink()
            target.symlink_to(canary)

            findings = chp.check_repo(root)
            self.assertTrue(any(f.code == "unreadable-help-doc" for f in findings))

    def test_oversized_binary_utf16_and_bad_utf8_files(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _make_aligned_repo(root)

            _write(root / "docs" / "help-vilna.md", b"a" * (chp.MAX_FILE_BYTES + 10))
            findings = chp.check_repo(root)
            self.assertTrue(
                any(f.code == "unreadable-help-doc" and "size limit" in f.message for f in findings)
            )

            _write(root / "docs" / "help-vilna.md", b"# Hi\x00\n")
            findings = chp.check_repo(root)
            self.assertTrue(
                any(f.code == "unreadable-help-doc" and "NUL" in f.message for f in findings)
            )

            _write(root / "docs" / "help-vilna.md", "# Hi\n".encode("utf-16"))
            findings = chp.check_repo(root)
            self.assertTrue(
                any(f.code == "unreadable-help-doc" and "UTF-16" in f.message for f in findings)
            )

            _write(root / "docs" / "help-vilna.md", b"\x80\x81\xff\n")
            findings = chp.check_repo(root)
            self.assertTrue(
                any(f.code == "unreadable-help-doc" and "UTF-8" in f.message for f in findings)
            )

    def test_utf8_bom_crlf_and_no_final_newline_are_accepted(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _make_aligned_repo(root)
            p = root / "docs" / "help-vilna.md"
            raw = (
                "\ufeff" + p.read_text(encoding="utf-8").replace("\n", "\r\n").rstrip("\r\n")
            ).encode("utf-8")
            p.write_bytes(raw)
            self.assertEqual([], chp.check_repo(root))

    def test_doc_too_long_limit(self) -> None:
        text = SPDX + "# Title\n\n## Sec\n\n" + ("line\n" * (chp.MAX_LINES + 5))
        _doc, findings = chp.parse_help_doc("en", "docs/help-vilna.md", text)
        self.assertTrue(any(f.code == "doc-too-long" for f in findings))

    def test_broken_spec_files_do_not_crash_inventory(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _make_aligned_repo(root)
            _write(root / "obs" / "images" / "Vilna" / "Vilna.kiwi", "<broken xml")
            _write(root / "obs" / "packages" / "vilna-software-picks" / "picks.toml", "[[bad =")
            _write(root / "gloxi" / "src" / "gloxi" / "cli.py", "def broken(:\n")
            inv = chp.build_inventory(root)
            self.assertIn("vilna-deb", inv.commands)


class TestRealRepositoryInventory(unittest.TestCase):
    def test_real_repo_inventory_and_references(self) -> None:
        inv = chp.build_inventory(chp.ROOT)
        self.assertIn("gloxi", inv.commands)
        self.assertIn("check", inv.subcommands.get("gloxi", set()))
        self.assertIn("vilna-deb", inv.commands)
        self.assertIn("remove", inv.subcommands.get("vilna-deb", set()))
        self.assertIn("com.valvesoftware.Steam", inv.flatpak_ids)
        self.assertIn("com.heroicgameslauncher.hgl", inv.flatpak_ids)
        self.assertIn("net.lutris.Lutris", inv.flatpak_ids)
        self.assertIn("~/Documents", inv.home_paths)

        findings = chp.check_repo(chp.ROOT)
        ref_errors = [
            f for f in findings if f.code.startswith(("unknown-", "missing-repo-", "broken-link"))
        ]
        self.assertEqual([], ref_errors, f"Unexpected reference errors: {ref_errors}")


if __name__ == "__main__":
    unittest.main()
