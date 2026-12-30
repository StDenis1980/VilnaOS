#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Tests for tools/check_mime_defaults.py (default applications of common file types).

Every repository here is invented: applications such as "org.example.Writer"
and packages such as "example-deb". The only real files read are those of this
repository, and they are only read.

Run: python3 -m pytest tools/test_check_mime_defaults.py
"""

from __future__ import annotations

import contextlib
import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.dont_write_bytecode = True
ROOT = Path(__file__).resolve().parent.parent
TOOLS = ROOT / "tools"
SCRIPT = TOOLS / "check_mime_defaults.py"
sys.path.insert(0, str(TOOLS))

import check_mime_defaults as cm  # noqa: E402  (after sys.path.insert above)

WRITER = "org.example.Writer"
VIEWER = "org.example.Viewer"
PLAYER = "org.example.Player"


def desktop(app: str, mimes: list[str], kind: str = "Application", hidden: bool = False) -> str:
    lines = ["[Desktop Entry]", f"Type={kind}", f"Name={app}", f"Exec={app.lower()} %f"]
    if hidden:
        lines.append("Hidden=true")
    if mimes:
        lines.append("MimeType=" + ";".join(mimes) + ";")
    return "\n".join(lines) + "\n"


class Repo:
    """An invented repository with the files the check reads."""

    def __init__(self, base: Path) -> None:
        self.root = base
        self.mimeapps: list[str] = ["[Default Applications]"]
        self.conf: list[str] = []
        self.flathub: list[str] = []
        self.vilna: list[str] = []
        self.yaml_flatpaks: list[str] = []
        self.yaml_rpms: list[str] = []
        self.pattern: list[str] = []
        self.files: dict[str, str] = {}

    def write(self) -> Path:
        def put(rel: str, text: str) -> None:
            path = self.root / rel
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text, encoding="utf-8")

        put(cm.MIMEAPPS, "\n".join(self.mimeapps) + "\n")
        put(cm.DEFAULTS_CONF, "\n".join(self.conf) + "\n")
        put(cm.FLATHUB_LIST, "\n".join(self.flathub) + "\n")
        put(cm.VILNA_LIST, "\n".join(self.vilna) + "\n")
        yaml = ["vilna:", "  packages:"]
        yaml += [f"    - {{name: {n}, license: MIT, status: obs}}" for n in self.yaml_rpms]
        yaml += ["", "flatpak_defaults:"] + [f"  - {n}" for n in self.yaml_flatpaks]
        put(cm.PACKAGES_YAML, "\n".join(yaml) + "\n")
        spec = ["Name: patterns-example"] + [f"Requires:       {n}" for n in self.pattern]
        put(cm.PATTERN_SPEC, "\n".join(spec) + "\n")
        for rel, text in self.files.items():
            put(rel, text)
        return self.root


def run(*argv: str, env: dict[str, str] | None = None) -> tuple[int, str, str]:
    out, err = io.StringIO(), io.StringIO()
    old = dict(os.environ)
    try:
        os.environ.pop(cm.ENABLE_ENV, None)
        if env:
            os.environ.update(env)
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = cm.main(list(argv))
    finally:
        os.environ.clear()
        os.environ.update(old)
    return code, out.getvalue(), err.getvalue()


class TempCase(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.dir = Path(self.temp.name)
        self.saved = dict(cm.DESKTOP_PACKAGES)
        self.addCleanup(self.restore)
        cm.DESKTOP_PACKAGES.clear()
        cm.DESKTOP_PACKAGES.update(
            {
                f"{WRITER}.desktop": ("flatpak", WRITER),
                f"{VIEWER}.desktop": ("flatpak", VIEWER),
                f"{PLAYER}.desktop": ("flatpak", PLAYER),
                "org.example.Debs.desktop": (
                    "rpm",
                    "example-deb",
                    "debapps/data/org.example.Debs.desktop",
                    "obs/packages/example-deb/example-deb.spec",
                ),
                "org.example.Files.desktop": ("rpm", "example-files", None, None),
            }
        )

    def restore(self) -> None:
        cm.DESKTOP_PACKAGES.clear()
        cm.DESKTOP_PACKAGES.update(self.saved)

    def repo(self) -> Repo:
        """A small invented repository where every common type has a default."""
        repo = Repo(self.dir / "repo")
        repo.flathub = [VIEWER, PLAYER]
        repo.vilna = [WRITER]
        repo.yaml_flatpaks = [VIEWER, PLAYER, WRITER]
        repo.pattern = ["example-deb", "example-files"]
        repo.files["debapps/data/org.example.Debs.desktop"] = desktop(
            "org.example.Debs", ["application/vnd.debian.binary-package"]
        )
        repo.files["obs/packages/example-deb/example-deb.spec"] = (
            "Name: example-deb\n"
            "%install\n"
            "install -Dm0644 data/org.example.Debs.desktop \\\n"
            "  %{buildroot}%{_datadir}/applications/org.example.Debs.desktop\n"
            "%files\n"
            "%{_datadir}/applications/org.example.Debs.desktop\n"
        )
        repo.files["files/data/org.example.Files.desktop"] = desktop(
            "org.example.Files", ["inode/directory"]
        )
        for mime, _ in cm.COMMON_TYPES:
            if mime == "application/vnd.debian.binary-package":
                app = "org.example.Debs"
            elif mime == "inode/directory":
                app = "org.example.Files"
            elif mime.startswith(("image/", "text/html", "application/xhtml")):
                app = VIEWER
            elif mime.startswith(("audio/", "video/")) or mime in ARCHIVES:
                app = PLAYER
            else:
                app = WRITER
            repo.mimeapps.append(f"{mime}={app}.desktop")
        return repo

    def check(self, repo: Repo, *argv: str) -> tuple[int, dict]:
        root = repo.write()
        code, out, err = run("--enable", "--json", "--root", str(root), *argv)
        try:
            data = json.loads(out)
        except ValueError:
            raise AssertionError(f"no JSON (exit {code}): {out!r} {err!r}") from None
        return code, data

    def rules(self, repo: Repo, level: str = "error") -> tuple[int, list[str]]:
        code, data = self.check(repo)
        return code, [f["rule"] for f in data.get("findings", []) if f["level"] == level]

    def status(self, data: dict, mime: str) -> str:
        return next(r["status"] for r in data["results"] if r["type"] == mime)


ARCHIVES = frozenset(
    {
        "application/zip",
        "application/x-compressed-tar",
        "application/x-7z-compressed",
        "application/vnd.rar",
        "application/x-tar",
    }
)


class DataTests(unittest.TestCase):
    def test_common_types_are_unique_and_lowercase(self) -> None:
        mimes = [m for m, _ in cm.COMMON_TYPES]
        self.assertEqual(len(mimes), len(set(mimes)))
        for mime, label in cm.COMMON_TYPES:
            self.assertEqual(mime, mime.lower())
            self.assertRegex(mime, cm.MIME_TYPE)
            self.assertTrue(label)

    def test_task_types_are_listed(self) -> None:
        mimes = {m for m, _ in cm.COMMON_TYPES}
        for mime in (
            "application/pdf",
            "application/vnd.oasis.opendocument.text",
            "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
            "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            "application/vnd.openxmlformats-officedocument.presentationml.presentation",
            "text/plain",
            "image/png",
            "image/jpeg",
            "image/webp",
            "image/svg+xml",
            "audio/mpeg",
            "audio/ogg",
            "audio/flac",
            "video/mp4",
            "video/webm",
            "video/x-matroska",
            "application/zip",
            "application/x-compressed-tar",
            "application/x-7z-compressed",
            "text/html",
            "application/epub+zip",
        ):
            self.assertIn(mime, mimes)

    def test_mapping_is_well_formed(self) -> None:
        for desktop_id, mapping in cm.DESKTOP_PACKAGES.items():
            self.assertRegex(desktop_id, cm.DESKTOP_ID)
            self.assertIn(mapping[0], ("flatpak", "rpm"))
            if mapping[0] == "flatpak":
                self.assertEqual(len(mapping), 2)
                self.assertEqual(desktop_id, mapping[1] + ".desktop")
            else:
                self.assertEqual(len(mapping), 4)

    def test_enable_env_name(self) -> None:
        self.assertEqual(cm.ENABLE_ENV, "VILNA_CHECK_MIME_DEFAULTS")


class GoodRepository(TempCase):
    def test_all_defaults_present(self) -> None:
        code, rules = self.rules(self.repo())
        self.assertEqual((code, rules), (0, []))

    def test_flatpak_desktop_not_in_repo_is_a_warning(self) -> None:
        code, warnings = self.rules(self.repo(), "warning")
        self.assertEqual(code, 0)
        self.assertIn("mimetype-not-verifiable", warnings)

    def test_strict_turns_warnings_into_failure(self) -> None:
        repo = self.repo()
        code, _ = self.check(repo, "--strict")
        self.assertEqual(code, 1)

    def test_summary_counts_types(self) -> None:
        root = self.repo().write()
        code, out, _ = run("--enable", "--root", str(root))
        self.assertEqual(code, 0)
        self.assertIn(f"{len(cm.COMMON_TYPES)} common types checked", out)

    def test_repo_desktop_declaring_type_is_ok(self) -> None:
        _, data = self.check(self.repo())
        self.assertEqual(self.status(data, "application/vnd.debian.binary-package"), "ok")


class MissingAndDangling(TempCase):
    def drop(self, repo: Repo, mime: str) -> None:
        repo.mimeapps = [line for line in repo.mimeapps if not line.startswith(mime + "=")]

    def test_missing_default(self) -> None:
        repo = self.repo()
        self.drop(repo, "application/pdf")
        code, rules = self.rules(repo)
        self.assertEqual(code, 1)
        self.assertEqual(rules, ["no-default"])

    def test_empty_default(self) -> None:
        repo = self.repo()
        self.drop(repo, "application/pdf")
        repo.mimeapps.append("application/pdf=")
        code, rules = self.rules(repo)
        self.assertEqual((code, rules), (1, ["empty-default"]))

    def test_unknown_handler(self) -> None:
        repo = self.repo()
        self.drop(repo, "application/pdf")
        repo.mimeapps.append("application/pdf=org.example.Gone.desktop")
        code, rules = self.rules(repo)
        self.assertEqual((code, rules), (1, ["unknown-handler"]))

    def test_bad_desktop_id(self) -> None:
        repo = self.repo()
        self.drop(repo, "application/pdf")
        repo.mimeapps.append("application/pdf=/usr/bin/example")
        code, rules = self.rules(repo)
        self.assertEqual((code, rules), (1, ["bad-desktop-id"]))

    def test_flatpak_not_installed(self) -> None:
        repo = self.repo()
        repo.vilna = []
        repo.yaml_flatpaks = [VIEWER, PLAYER]
        code, rules = self.rules(repo)
        self.assertEqual(code, 1)
        self.assertTrue(rules)
        self.assertEqual(set(rules), {"handler-not-in-image"})

    def test_rpm_not_in_image(self) -> None:
        repo = self.repo()
        repo.pattern = ["example-files"]
        code, rules = self.rules(repo)
        self.assertEqual((code, rules), (1, ["handler-not-in-image"]))

    def test_rpm_listed_in_packages_yaml_counts(self) -> None:
        repo = self.repo()
        repo.pattern = ["example-files"]
        repo.yaml_rpms = ["example-deb"]
        code, rules = self.rules(repo)
        self.assertEqual((code, rules), (0, []))

    def test_handler_desktop_missing(self) -> None:
        repo = self.repo()
        del repo.files["debapps/data/org.example.Debs.desktop"]
        code, rules = self.rules(repo)
        self.assertEqual((code, rules), (1, ["handler-missing"]))

    def test_handler_not_shipped_by_spec(self) -> None:
        repo = self.repo()
        repo.files["obs/packages/example-deb/example-deb.spec"] = "Name: example-deb\n"
        code, rules = self.rules(repo)
        self.assertEqual((code, rules), (1, ["handler-not-shipped"]))

    def test_handler_lacks_type(self) -> None:
        repo = self.repo()
        repo.files["debapps/data/org.example.Debs.desktop"] = desktop(
            "org.example.Debs", ["application/x-deb"]
        )
        code, rules = self.rules(repo)
        self.assertEqual((code, rules), (1, ["handler-lacks-type"]))

    def test_handler_hidden(self) -> None:
        repo = self.repo()
        repo.files["debapps/data/org.example.Debs.desktop"] = desktop(
            "org.example.Debs", ["application/vnd.debian.binary-package"], hidden=True
        )
        code, rules = self.rules(repo)
        self.assertEqual((code, rules), (1, ["handler-not-application"]))

    def test_handler_not_application(self) -> None:
        repo = self.repo()
        repo.files["debapps/data/org.example.Debs.desktop"] = desktop(
            "org.example.Debs", ["application/vnd.debian.binary-package"], kind="Link"
        )
        code, rules = self.rules(repo)
        self.assertEqual((code, rules), (1, ["handler-not-application"]))

    def test_repo_desktop_without_mapping(self) -> None:
        repo = self.repo()
        repo.files["other/org.example.Other.desktop"] = desktop(
            "org.example.Other", ["application/pdf"]
        )
        self.drop(repo, "application/pdf")
        repo.mimeapps.append("application/pdf=org.example.Other.desktop")
        code, rules = self.rules(repo)
        self.assertEqual((code, rules), (1, ["unknown-handler"]))

    def test_only_first_handler_counts(self) -> None:
        repo = self.repo()
        self.drop(repo, "application/pdf")
        repo.mimeapps.append(f"application/pdf=org.example.Gone.desktop;{WRITER}.desktop;")
        code, rules = self.rules(repo)
        self.assertEqual((code, rules), (1, ["unknown-handler"]))

    def test_added_associations_are_not_defaults(self) -> None:
        repo = self.repo()
        self.drop(repo, "application/pdf")
        repo.mimeapps += ["[Added Associations]", f"application/pdf={WRITER}.desktop;"]
        code, rules = self.rules(repo)
        self.assertEqual((code, rules), (1, ["no-default"]))


class DefaultsConf(TempCase):
    def drop(self, repo: Repo, mime: str) -> None:
        repo.mimeapps = [line for line in repo.mimeapps if not line.startswith(mime + "=")]

    def test_conf_default_counts(self) -> None:
        repo = self.repo()
        self.drop(repo, "x-scheme-handler/https")
        repo.conf.append(f"x-scheme-handler/https={VIEWER}.desktop")
        code, rules = self.rules(repo)
        self.assertEqual((code, rules), (0, []))

    def test_conflicting_defaults(self) -> None:
        repo = self.repo()
        repo.conf.append(f"application/pdf={VIEWER}.desktop")
        code, rules = self.rules(repo)
        self.assertEqual((code, rules), (1, ["conflicting-defaults"]))

    def test_same_default_twice_is_a_warning(self) -> None:
        repo = self.repo()
        repo.conf.append(f"application/pdf={WRITER}.desktop")
        code, rules = self.rules(repo)
        self.assertEqual((code, rules), (0, []))
        _, warnings = self.rules(repo, "warning")
        self.assertIn("duplicate-default", warnings)

    def test_duplicate_in_mimeapps(self) -> None:
        repo = self.repo()
        repo.mimeapps.append(f"application/pdf={VIEWER}.desktop")
        code, rules = self.rules(repo)
        self.assertEqual((code, rules), (0, []))
        _, warnings = self.rules(repo, "warning")
        self.assertIn("duplicate-default", warnings)

    def test_preferred_only_when_repo_desktop_declares_type(self) -> None:
        repo = self.repo()
        self.drop(repo, "inode/directory")
        repo.conf.append("org.example.Files.desktop")
        code, data = self.check(repo)
        self.assertEqual(code, 0)
        self.assertEqual(self.status(data, "inode/directory"), "preferred-only")

    def test_preferred_app_without_desktop_in_repo_is_not_evidence(self) -> None:
        repo = self.repo()
        self.drop(repo, "audio/mpeg")
        repo.conf.append(f"{PLAYER}.desktop")
        code, rules = self.rules(repo)
        self.assertEqual((code, rules), (1, ["no-default"]))

    def test_not_preferred_app_is_ignored(self) -> None:
        repo = self.repo()
        self.drop(repo, "inode/directory")
        repo.conf += ["org.example.Files.desktop", "!org.example.Files.desktop"]
        code, rules = self.rules(repo)
        self.assertEqual((code, rules), (1, ["no-default"]))

    def test_case_of_mime_type_does_not_matter(self) -> None:
        repo = self.repo()
        self.drop(repo, "image/svg+xml")
        repo.mimeapps.append(f"image/SVG+xml={VIEWER}.desktop")
        code, rules = self.rules(repo)
        self.assertEqual((code, rules), (0, []))

    def test_flatpak_lists_differ_warning(self) -> None:
        repo = self.repo()
        repo.yaml_flatpaks = [VIEWER, WRITER]
        code, warnings = self.rules(repo, "warning")
        self.assertEqual(code, 0)
        self.assertIn("flatpak-lists-differ", warnings)


class InputErrors(TempCase):
    def run_root(self, root: Path) -> tuple[int, str]:
        code, out, err = run("--enable", "--root", str(root))
        return code, out + err

    def test_missing_file(self) -> None:
        repo = self.repo()
        root = repo.write()
        (root / cm.MIMEAPPS).unlink()
        code, text = self.run_root(root)
        self.assertEqual(code, 2)
        self.assertIn("gnome-mimeapps.list", text)

    def test_symlink_not_followed(self) -> None:
        repo = self.repo()
        root = repo.write()
        target = self.dir / "outside.list"
        target.write_text("[Default Applications]\n", encoding="utf-8")
        (root / cm.MIMEAPPS).unlink()
        (root / cm.MIMEAPPS).symlink_to(target)
        code, text = self.run_root(root)
        self.assertEqual(code, 2)
        self.assertIn("symbolic link", text)

    def test_folder_instead_of_file(self) -> None:
        repo = self.repo()
        root = repo.write()
        (root / cm.MIMEAPPS).unlink()
        (root / cm.MIMEAPPS).mkdir()
        code, _ = self.run_root(root)
        self.assertEqual(code, 2)

    def test_fifo_does_not_block(self) -> None:
        repo = self.repo()
        root = repo.write()
        (root / cm.MIMEAPPS).unlink()
        os.mkfifo(root / cm.MIMEAPPS)
        code, _ = self.run_root(root)
        self.assertEqual(code, 2)

    def test_nul_byte(self) -> None:
        repo = self.repo()
        root = repo.write()
        (root / cm.MIMEAPPS).write_bytes(b"[Default Applications]\n\x00\n")
        code, text = self.run_root(root)
        self.assertEqual(code, 2)
        self.assertIn("NUL", text)

    def test_not_utf8(self) -> None:
        repo = self.repo()
        root = repo.write()
        (root / cm.DEFAULTS_CONF).write_bytes(b"\xff\xfe\xfd\n")
        code, text = self.run_root(root)
        self.assertEqual(code, 2)
        self.assertIn("UTF-8", text)

    def test_too_large(self) -> None:
        repo = self.repo()
        root = repo.write()
        (root / cm.MIMEAPPS).write_bytes(b"#" + b"a" * (cm.MAX_FILE_BYTES + 1))
        code, text = self.run_root(root)
        self.assertEqual(code, 2)
        self.assertIn("larger", text)

    def test_bom_and_crlf_are_read(self) -> None:
        repo = self.repo()
        root = repo.write()
        text = (root / cm.MIMEAPPS).read_text(encoding="utf-8")
        (root / cm.MIMEAPPS).write_bytes(b"\xef\xbb\xbf" + text.replace("\n", "\r\n").encode())
        code, _, _ = run("--enable", "--root", str(root))
        self.assertEqual(code, 0)

    def test_root_is_a_file(self) -> None:
        path = self.dir / "file"
        path.write_text("x", encoding="utf-8")
        code, _ = self.run_root(path)
        self.assertEqual(code, 2)

    def test_control_characters_are_escaped(self) -> None:
        repo = self.repo()
        self.drop_pdf(repo)
        repo.mimeapps.append("application/pdf=\x1b[31m\u202eevil.desktop")
        root = repo.write()
        code, out, _ = run("--enable", "--root", str(root))
        self.assertEqual(code, 1)
        self.assertNotIn("\x1b", out)
        self.assertNotIn("\u202e", out)
        self.assertIn("\\u001b", out)

    def drop_pdf(self, repo: Repo) -> None:
        repo.mimeapps = [x for x in repo.mimeapps if not x.startswith("application/pdf=")]


class CommandLine(TempCase):
    def test_off_by_default(self) -> None:
        code, _, err = run()
        self.assertEqual(code, 2)
        self.assertIn(cm.ENABLE_ENV, err)

    def test_env_enables(self) -> None:
        root = self.repo().write()
        code, _, _ = run("--root", str(root), env={cm.ENABLE_ENV: "1"})
        self.assertEqual(code, 0)

    def test_env_other_value_does_not_enable(self) -> None:
        root = self.repo().write()
        code, _, _ = run("--root", str(root), env={cm.ENABLE_ENV: "yes"})
        self.assertEqual(code, 2)

    def test_help(self) -> None:
        code, out, _ = run("--help")
        self.assertEqual(code, 0)
        self.assertIn("--enable", out)

    def test_unknown_option(self) -> None:
        code, _, _ = run("--enable", "--no-such-option")
        self.assertEqual(code, 2)

    def test_positional_argument_is_refused(self) -> None:
        code, _, _ = run("--enable", "README.md")
        self.assertEqual(code, 2)

    def test_json_error_is_json(self) -> None:
        code, out, _ = run("--json")
        self.assertEqual(code, 2)
        self.assertEqual(json.loads(out)["exit_code"], 2)

    def test_script_runs(self) -> None:
        # The subprocess loads the real mapping, so it checks this repository.
        done = subprocess.run(
            [sys.executable, str(SCRIPT), "--enable", "--json"],
            capture_output=True,
            text=True,
            timeout=60,
            check=False,
        )
        self.assertIn(done.returncode, (0, 1), done.stderr)
        self.assertEqual(json.loads(done.stdout)["types"], len(cm.COMMON_TYPES))


class RealRepository(unittest.TestCase):
    def test_real_repository_is_checked(self) -> None:
        code, out, err = run("--enable", "--json")
        self.assertIn(code, (0, 1), err)
        data = json.loads(out)
        self.assertEqual(data["types"], len(cm.COMMON_TYPES))
        self.assertEqual(len(data["results"]), len(cm.COMMON_TYPES))

    def test_real_deb_handler_declares_its_type(self) -> None:
        _, out, _ = run("--enable", "--json")
        data = json.loads(out)
        row = next(
            r for r in data["results"] if r["type"] == "application/vnd.debian.binary-package"
        )
        self.assertEqual(row["status"], "ok")

    def test_module_file_is_in_this_tree(self) -> None:
        self.assertEqual(Path(cm.__file__).resolve().parent, TOOLS.resolve())


if __name__ == "__main__":
    unittest.main()
