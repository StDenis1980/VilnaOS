# SPDX-License-Identifier: Apache-2.0
"""What the app catalogues say: AppStream files of Flatpak remotes, and the
«Рекомендовано Vilna» picks (obs/packages/vilna-software-picks).

Everything read here is written by other people (app developers, Flathub),
so it is read defensively: a size limit, no external entities (expat does
not fetch them), short fields only, and nothing is ever run.
"""

from __future__ import annotations

import gzip
import io
import re
import xml.etree.ElementTree as ET
from collections.abc import Iterable, Iterator
from dataclasses import dataclass, field
from pathlib import Path

# A Flathub appstream.xml is ~50 MB unpacked; anything far larger is not one.
MAX_APPSTREAM_BYTES = 256 * 1024 * 1024
MAX_FIELD_CHARS = 300
MAX_LANGUAGES = 200  # translations of one name or summary kept
MAX_LANG_CHARS = 35  # BCP 47 tags are short
XML_LANG = "{http://www.w3.org/XML/1998/namespace}lang"

# Where GNOME Software reads AppStream catalogues from (vilna-software-picks
# README): the package installs into /usr/share, a person trying it on Aeon
# puts a copy into /var/lib. The later file wins.
PICKS_FILES = (
    Path("/usr/share/swcatalog/xml/vilna-software-picks.xml"),
    Path("/var/lib/swcatalog/xml/vilna-software-picks.xml"),
)
# What «Крамниця» does not show (obs/packages/vilna-store-content, ADR 0037 p. 11).
HIDDEN_FILES = (
    Path("/usr/share/swcatalog/xml/vilna-store-hidden.xml"),
    Path("/var/lib/swcatalog/xml/vilna-store-hidden.xml"),
)
PICK_KEY = "Vilna::Pick"
VERIFIED_KEY = "flathub::verification::verified"

# Flatpak app ids: at least three parts, letters, digits, _ and - (flatpak's
# own rule), at most 255 characters.
_APP_ID = re.compile(r"[A-Za-z_][A-Za-z0-9_]*(\.[A-Za-z_][A-Za-z0-9_-]*){2,}")


def is_app_id(s: object) -> bool:
    return isinstance(s, str) and len(s) <= 255 and bool(_APP_ID.fullmatch(s))


@dataclass
class Component:
    """One app as a catalogue describes it."""

    id: str
    names: dict[str, str] = field(default_factory=dict)  # "" = untranslated
    summaries: dict[str, str] = field(default_factory=dict)
    developer: str = ""
    license: str = ""
    categories: list[str] = field(default_factory=list)
    keywords: list[str] = field(default_factory=list)
    custom: dict[str, str] = field(default_factory=dict)

    def name(self, language: str = "") -> str:
        return _localized(self.names, language) or self.id

    def summary(self, language: str = "") -> str:
        return _localized(self.summaries, language)

    @property
    def verified(self) -> bool:
        return self.custom.get(VERIFIED_KEY, "").lower() == "true"

    def words(self) -> str:
        """Everything a search may match, lower case, every language."""
        parts = [self.id, *self.names.values(), *self.summaries.values()]
        parts += self.keywords + self.categories
        return " ".join(parts).casefold()


def _localized(values: dict[str, str], language: str) -> str:
    if language:
        for key in (language, language.split("_")[0].split("-")[0]):
            if values.get(key):
                return values[key]
    return values.get("", "") or values.get("en", "")


def _text(el: ET.Element) -> str:
    text = " ".join("".join(el.itertext()).split())
    return text[:MAX_FIELD_CHARS]


def _app_id(raw: str) -> str:
    # Old catalogues name an app by its desktop file.
    return raw[: -len(".desktop")] if raw.endswith(".desktop") else raw


def _flatpak_id(el: ET.Element) -> str:
    """The id in the app's Flatpak ref (``app/<id>/<arch>/<branch>``), or ""."""
    for bundle in el.findall("bundle"):
        parts = (bundle.text or "").strip().split("/")
        if bundle.get("type") == "flatpak" and len(parts) == 4 and parts[0] == "app":
            return parts[1] if is_app_id(parts[1]) else ""
    return ""


def _component(el: ET.Element) -> Component | None:
    if el.get("type") not in (None, "desktop", "desktop-application", "console-application"):
        return None
    id_el = el.find("id")
    if id_el is None or not id_el.text:
        return None
    app_id = _flatpak_id(el) or _app_id(id_el.text.strip())
    if not is_app_id(app_id):
        return None
    c = Component(id=app_id)
    for child in el:
        lang = child.get(XML_LANG, "")
        if len(lang) > MAX_LANG_CHARS:
            continue
        if child.tag == "name" and (lang in c.names or len(c.names) < MAX_LANGUAGES):
            c.names[lang] = _text(child)
        elif child.tag == "summary" and (lang in c.summaries or len(c.summaries) < MAX_LANGUAGES):
            c.summaries[lang] = _text(child)
        elif child.tag == "developer_name" and not lang and not c.developer:
            c.developer = _text(child)
        elif child.tag == "developer":
            name = child.find("name")
            if name is not None and not name.get(XML_LANG):
                c.developer = _text(name)
        elif child.tag == "project_license":
            c.license = _text(child)
        elif child.tag == "categories":
            c.categories = [_text(x) for x in child.findall("category")][:20]
        elif child.tag == "keywords":
            c.keywords = [_text(x) for x in child.findall("keyword")][:50]
        elif child.tag in ("custom", "metadata"):
            for v in child.findall("value"):
                key = v.get("key")
                if key:
                    c.custom[key[:100]] = _text(v)
    return c


def read_components(path: Path) -> Iterator[Component]:
    """The apps in one AppStream file (``.xml`` or ``.xml.gz``)."""
    if path.suffix == ".gz":
        raw = _gunzip(path)
    else:
        with path.open("rb") as f:  # never more than a catalogue can be
            raw = f.read(MAX_APPSTREAM_BYTES + 1)
    yield from parse_components(raw)


def _gunzip(path: Path) -> bytes:
    with gzip.open(path, "rb") as f:
        data = f.read(MAX_APPSTREAM_BYTES + 1)
    if len(data) > MAX_APPSTREAM_BYTES:
        raise ValueError(f"{path}: larger than an app catalogue can be")
    return data


def parse_components(raw: bytes) -> Iterator[Component]:
    if len(raw) > MAX_APPSTREAM_BYTES:
        raise ValueError("larger than an app catalogue can be")
    for _event, el in ET.iterparse(io.BytesIO(raw), events=("end",)):
        if el.tag == "component":
            c = _component(el)
            el.clear()
            if c is not None:
                yield c


def _own_entries(path: Path) -> Iterator[tuple[str, ET.Element]]:
    """The components of one of Vilna's own catalogue files, with the id as written:
    its ids are the Flatpak ids, and org.telegram.desktop ends so for real."""
    with path.open("rb") as f:
        raw = f.read(MAX_APPSTREAM_BYTES + 1)
    if len(raw) > MAX_APPSTREAM_BYTES:
        raise ValueError(f"{path}: larger than an app catalogue can be")
    for el in ET.fromstring(raw).iter("component"):
        app_id = (el.findtext("id") or "").strip()
        if is_app_id(app_id):
            yield app_id, el


def read_picks(files: Iterable[Path] = PICKS_FILES) -> dict[str, str]:
    """``{app id: section}`` of «Рекомендовано Vilna»; missing files are skipped."""
    picks: dict[str, str] = {}
    for path in files:
        try:
            entries = list(_own_entries(path))
        except (OSError, ValueError, LookupError, ET.ParseError):
            continue
        for app_id, el in entries:
            for value in el.findall("custom/value"):
                if value.get("key") == PICK_KEY and _text(value):
                    picks[app_id] = _text(value)
    return picks


def read_hidden(files: Iterable[Path] = HIDDEN_FILES) -> frozenset[str]:
    """The ids of ``merge="remove-component"`` entries; missing files are skipped."""
    hidden: set[str] = set()
    for path in files:
        try:
            hidden.update(
                i for i, el in _own_entries(path) if el.get("merge") == "remove-component"
            )
        except (OSError, ValueError, LookupError, ET.ParseError):
            continue
    return frozenset(hidden)
