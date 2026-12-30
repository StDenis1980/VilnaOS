#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""The pre-installation checklist on the site, and the installer code behind it.

Run: python3 -m pytest -p no:cacheprovider tools/test_site_preinstall_d356.py
"""

from __future__ import annotations

import ast
import json
import sys
from html.parser import HTMLParser
from pathlib import Path

import pytest

sys.dont_write_bytecode = True
ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))

import build_site  # noqa: E402  (after sys.path.insert above)

INSTALLER = ROOT / "installer" / "src" / "vilna_installer"
KEYS = ("preinstall_h", "preinstall_erase", "preinstall_backup", "preinstall_bitlocker")
HEADINGS = {
    "en": "Check before installing Vilna",
    "uk": "Перевірте перед встановленням Vilna",
    "es": "Comprueba esto antes de instalar Vilna",
}


class Checklist(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.lang = ""
        self.active = False
        self.sections = 0
        self.tag = ""
        self.heading = ""
        self.items: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        values = dict(attrs)
        if tag == "html":
            self.lang = values.get("lang") or ""
        if tag == "section" and values.get("id") == "before-installing":
            self.active = True
            self.sections += 1
        if self.active:
            self.tag = tag
            if tag == "li":
                self.items.append("")

    def handle_endtag(self, tag: str) -> None:
        if tag == "section" and self.active:
            self.active = False
        if self.active or tag == "section":
            self.tag = ""

    def handle_data(self, data: str) -> None:
        if not self.active:
            return
        if self.tag == "h2":
            self.heading += data
        elif self.tag == "li":
            self.items[-1] += data


def parse(text: str) -> Checklist:
    parser = Checklist()
    parser.feed(text)
    parser.close()
    return parser


def catalogue(lang: str) -> dict[str, str]:
    path = ROOT / "site" / "src" / "i18n" / f"{lang}.json"
    return json.loads(path.read_text(encoding="utf-8"))


def constant(filename: str, name: str) -> str:
    tree = ast.parse((INSTALLER / filename).read_text(encoding="utf-8"))
    for node in tree.body:
        if isinstance(node, ast.Assign) and any(
            isinstance(target, ast.Name) and target.id == name for target in node.targets
        ):
            value = ast.literal_eval(node.value)
            assert isinstance(value, str)
            return value
    raise AssertionError(f"{filename} no longer defines {name}")


@pytest.mark.parametrize(
    ("filename", "name", "fragment"),
    [
        ("wizard.py", "ERASE_AND_INSTALL", "Erase the whole disk"),
        ("wizard.py", "WILL_ERASE", "Everything on this disk will be erased"),
        (
            "conversation.py",
            "OLD_FILES_QUESTION",
            "copy anything you need to another disk or a USB stick first",
        ),
        ("precheck.py", "BITLOCKER", "make sure you have its recovery key"),
    ],
)
def test_installer_supports_the_checklist(filename: str, name: str, fragment: str) -> None:
    assert fragment in constant(filename, name)


@pytest.mark.parametrize("lang", list(build_site.LANGUAGES))
def test_every_language_shows_the_checklist(lang: str) -> None:
    prefix = "" if lang == build_site.DEFAULT else f"{lang}/"
    path = ROOT / "site" / "public" / prefix / "features" / "index.html"
    page = parse(path.read_text(encoding="utf-8"))
    strings = catalogue(lang)
    assert page.lang == lang
    assert page.sections == 1
    assert all(strings.get(key, "").strip() for key in KEYS)
    assert page.heading == strings["preinstall_h"]
    assert page.items == [strings[key] for key in KEYS[1:]]
    assert "BitLocker" in page.items[2]
    if lang in HEADINGS:
        assert page.heading == HEADINGS[lang]


def test_builder_renders_the_same_checklist() -> None:
    strings = build_site.load_strings()
    for lang in build_site.LANGUAGES:
        rendered = build_site.render(lang, strings[lang])
        prefix = "" if lang == build_site.DEFAULT else f"{lang}/"
        rel = prefix + "features/index.html"
        published = (ROOT / "site" / "public" / rel).read_text(encoding="utf-8")
        assert rendered[rel] == published
        assert parse(rendered[rel]).sections == 1


def test_installer_checklist_is_not_on_the_gloxi_download_page() -> None:
    # The Gloxi page offers a Flatpak; installing it does not erase a disk.
    base = ROOT / "site" / "public"
    for lang in build_site.LANGUAGES:
        prefix = "" if lang == build_site.DEFAULT else f"{lang}/"
        features = (base / prefix / "features" / "index.html").read_text(encoding="utf-8")
        gloxi = (base / prefix / "gloxi" / "index.html").read_text(encoding="utf-8")
        assert parse(features).sections == 1
        assert parse(gloxi).sections == 0
