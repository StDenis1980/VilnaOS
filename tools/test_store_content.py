#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Tests for obs/packages/vilna-store-content/build_store.py (ADR 0037).

Run: python3 tools/test_store_content.py
"""

from __future__ import annotations

import copy
import datetime as dt
import json
import re
import sys
import tempfile
import unittest
from pathlib import Path

sys.dont_write_bytecode = True  # the package folder is copied to OBS as is
ROOT = Path(__file__).resolve().parent.parent
STORE_DIR = ROOT / "obs" / "packages" / "vilna-store-content"
PICKS = ROOT / "obs" / "packages" / "vilna-software-picks" / "picks.toml"
sys.path.insert(0, str(STORE_DIR))

import build_store  # after sys.path.insert above
import covers  # same folder

import importlib.util

GS_DIR = ROOT / "obs" / "packages" / "gnome-software"
_spec = importlib.util.spec_from_file_location("vilna_store_sections", GS_DIR / "vilna-store-sections.py")
store_sections = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(store_sections)


def slot(page="games", position=1, kind="editorial", app="net.supertuxkart.SuperTuxKart",
         start="2026-12-01", end=None, sponsor=None):
    s = {"page": page, "position": position, "kind": kind, "app": app, "start": start,
         "headline": {"uk": "Заголовок", "en": "Headline"}}
    if end:
        s["end"] = end
    if sponsor:
        s["sponsor"] = sponsor
    return s


SPONSOR = {"name": "Example Studio", "payer": "Example Studio S.L."}


class Base(unittest.TestCase):
    def setUp(self) -> None:
        self.sections = build_store.load(STORE_DIR / "sections.toml")
        self.picks = build_store.picked_apps(build_store.load(PICKS))

    def errors(self, slots, enabled=True, picks=None):
        showcase = {"sponsored_enabled": enabled, "slot": slots}
        return build_store.validate_showcase(showcase, self.sections, self.picks if picks is None else picks)


class RealData(Base):
    """The committed sections and showcase follow ADR 0037."""

    def test_committed_files_are_valid(self) -> None:
        showcase = build_store.load(STORE_DIR / "showcase.toml")
        self.assertEqual(build_store.validate_sections(self.sections), [])
        self.assertEqual(build_store.validate_showcase(showcase, self.sections, self.picks), [])

    def test_paid_promotion_is_off_until_decided(self) -> None:
        showcase = build_store.load(STORE_DIR / "showcase.toml")
        self.assertIs(showcase.get("sponsored_enabled"), False)

    def test_build_writes_json_the_store_reads(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            rc = build_store.main(["build", tmp])
            self.assertEqual(rc, 0)
            data = json.loads((Path(tmp) / "showcase.json").read_text(encoding="utf-8"))
            hidden_xml = (Path(tmp) / build_store.HIDDEN_XML).read_text(encoding="utf-8")
        self.assertIn('<component merge="remove-component">', hidden_xml)
        self.assertIn("<id>com.wps.Office</id>", hidden_xml)
        ids = [s["id"] for s in data["sections"]]
        self.assertEqual(ids[-1], build_store.OTHER)
        pages = [s["page"] for s in data["slots"]]
        self.assertEqual(pages[0], build_store.HOME, "home slots come first")
        order = {sid: n for n, sid in enumerate([build_store.HOME, build_store.HOME_CARD, *ids])}
        self.assertEqual(pages, sorted(pages, key=order.__getitem__))


class Sections(Base):
    def test_unknown_categories_fall_into_other(self) -> None:
        sections = self.sections["section"]
        self.assertEqual(build_store.section_for(["NoSuchCategory"], sections), build_store.OTHER)
        self.assertEqual(build_store.section_for([], sections), build_store.OTHER)
        self.assertNotEqual(build_store.section_for(["Game"], sections), build_store.OTHER)

    def test_other_must_stay_last(self) -> None:
        data = copy.deepcopy(self.sections)
        data["section"].insert(0, data["section"].pop())
        self.assertTrue(any("last" in e for e in build_store.validate_sections(data)))

    def test_without_other_a_program_could_be_lost(self) -> None:
        data = copy.deepcopy(self.sections)
        data["section"].pop()
        self.assertTrue(build_store.validate_sections(data))

    def test_a_category_belongs_to_one_section(self) -> None:
        data = copy.deepcopy(self.sections)
        data["section"][1]["categories"].append(data["section"][0]["categories"][0])
        self.assertTrue(any("already" in e for e in build_store.validate_sections(data)))

    def test_every_language_has_a_title(self) -> None:
        data = copy.deepcopy(self.sections)
        del data["section"][0]["title"]["eu"]
        self.assertTrue(build_store.validate_sections(data))


class Mosaic(Base):
    """ADR 0037 point 3: the cards beside the banner of the home page."""

    def test_home_sections_are_real_sections(self) -> None:
        for bad in (["nowhere"], ["other"], ["games", "games"], ["games", "work", "ai"]):
            showcase = {"sponsored_enabled": False, "slot": [], "home_sections": bad}
            self.assertTrue(build_store.validate_showcase(showcase, self.sections, self.picks), bad)

    def test_nothing_paid_on_the_card(self) -> None:
        paid = slot(page="home-card", kind="sponsored", sponsor=SPONSOR, end="2026-12-07")
        self.assertTrue(self.errors([paid]))
        self.assertEqual(self.errors([slot(page="home-card")]), [])


class Slots(Base):
    def test_plain_editorial_slot_passes(self) -> None:
        self.assertEqual(self.errors([slot()]), [])

    def test_vilna_pick_only_for_picked_apps(self) -> None:
        self.assertTrue(self.errors([slot(kind="vilna-pick", app="com.example.NotPicked")]))
        picked = sorted(self.picks)[0]
        self.assertEqual(self.errors([slot(kind="vilna-pick", app=picked)]), [])

    def test_two_slots_cannot_share_a_position_on_the_same_days(self) -> None:
        a = slot(end="2026-12-10")
        b = slot(app="org.wesnoth.Wesnoth", start="2026-12-05", end="2026-12-20")
        self.assertTrue(self.errors([a, b]))
        b_later = slot(app="org.wesnoth.Wesnoth", start="2026-12-11")
        self.assertEqual(self.errors([a, b_later]), [])

    def test_slot_on_unknown_page_fails(self) -> None:
        self.assertTrue(self.errors([slot(page="nowhere")]))


class Hidden(Base):
    """ADR 0037 point 11: apps the store does not show."""

    def hidden_errors(self, apps, slots=()):
        showcase = {"sponsored_enabled": False, "slot": list(slots)}
        return "\n".join(build_store.validate_hidden({"app": apps}, showcase, self.picks))

    def test_committed_list_is_valid(self) -> None:
        hidden = build_store.load(STORE_DIR / "hidden.toml")
        showcase = build_store.load(STORE_DIR / "showcase.toml")
        self.assertEqual(build_store.validate_hidden(hidden, showcase, self.picks), [])

    def test_hidden_app_says_why_and_when(self) -> None:
        out = self.hidden_errors([{"id": "org.example.Dubious", "reason": " ", "decided": "вчора"}])
        self.assertIn("reason is empty", out)
        self.assertIn("decided must be a date", out)

    def test_hidden_app_is_never_recommended_or_on_a_banner(self) -> None:
        app = {"id": "net.supertuxkart.SuperTuxKart", "reason": "Приклад.", "decided": dt.date(2026, 12, 2)}
        self.assertIn(app["id"], self.picks)
        out = self.hidden_errors([app], [slot(app=app["id"])])
        self.assertIn("also in «Рекомендовано Vilna»", out)
        self.assertIn("also on a banner", out)


class Texts(Base):
    """ADR 0037 point 6: the store's own words about apps."""

    def text(self, app="org.example.App", trust=(), **kw):
        three = ["a", "b", "c"]
        return {"id": app, "trust": list(trust), "hook": {"uk": "Так", "en": "Yes"},
                "reasons": {"uk": three, "en": three}, **kw}

    def text_errors(self, apps, hidden=()):
        sources = build_store.pick_sources(build_store.load(PICKS))
        hid = {"app": [{"id": i} for i in hidden]}
        return "\n".join(build_store.validate_texts({"app": apps}, hid, sources))

    def test_committed_texts_are_valid_and_cover_the_banners(self) -> None:
        texts = build_store.load(STORE_DIR / "texts.toml")
        hidden = build_store.load(STORE_DIR / "hidden.toml")
        self.assertEqual(self.text_errors(texts["app"], [a["id"] for a in hidden["app"]]), "")
        showcase = build_store.load(STORE_DIR / "showcase.toml")
        written = {a["id"] for a in texts["app"]}
        self.assertEqual({s["app"] for s in showcase["slot"]} - written, set())
        self.assertEqual(set(build_store.build(showcase, self.sections, texts)["texts"]), written)

    def test_three_reasons_in_ukrainian_and_english(self) -> None:
        self.assertEqual(self.text_errors([self.text()]), "")
        short = self.text(reasons={"uk": ["a", "b"], "en": ["a", "b", "c"]})
        self.assertIn("reasons has no proper uk", self.text_errors([short]))
        self.assertIn("hook has no proper en", self.text_errors([self.text(hook={"uk": "Так"})]))

    def test_trust_marks_agree_with_the_picks(self) -> None:
        self.assertIn("«free»", self.text_errors([self.text(trust=["free"])]))
        community = self.text("org.blender.Blender", ["verified-author"])
        out = self.text_errors([community])
        self.assertIn("«verified-author»", out)
        self.assertIn("«unofficial»", out)

    def test_nonfree_mark_only_for_apps_outside_the_picks(self) -> None:
        self.assertEqual(self.text_errors([self.text(trust=["nonfree"])]), "")
        self.assertIn("«nonfree»", self.text_errors([self.text("org.blender.Blender", ["nonfree"])]))
        self.assertIn("«nonfree»", self.text_errors([self.text(trust=["free", "nonfree"])]))

    def test_no_text_for_a_hidden_app(self) -> None:
        self.assertIn("hidden", self.text_errors([self.text()], ["org.example.App"]))


class Sponsored(Base):
    def paid(self, **kw):
        kw.setdefault("end", "2026-12-07")
        kw.setdefault("sponsor", SPONSOR)
        kw.setdefault("app", "com.example.Paid")
        return slot(kind="sponsored", **kw)

    def test_well_formed_paid_slot_passes_when_enabled(self) -> None:
        self.assertEqual(self.errors([self.paid()]), [])

    def test_paid_slot_refused_while_disabled(self) -> None:
        self.assertTrue(self.errors([self.paid()], enabled=False))

    def test_paid_slot_names_advertiser_and_payer(self) -> None:
        self.assertTrue(self.errors([self.paid(sponsor={"name": "Example Studio"})]))
        no_sponsor = self.paid()
        del no_sponsor["sponsor"]
        self.assertTrue(self.errors([no_sponsor]))

    def test_paid_slot_is_never_open_ended(self) -> None:
        s = self.paid()
        del s["end"]
        self.assertTrue(self.errors([s]))

    def test_one_paid_slot_per_page_per_day(self) -> None:
        a = self.paid()
        b = self.paid(position=2, app="com.example.Other", start="2026-12-06", end="2026-12-12")
        self.assertTrue(self.errors([a, b]))
        b_next_week = self.paid(position=2, app="com.example.Other", start="2026-12-08", end="2026-12-14")
        self.assertEqual(self.errors([a, b_next_week]), [])
        other_page = self.paid(page="music", app="com.example.Other")
        self.assertEqual(self.errors([a, other_page]), [])

    def test_paid_app_is_not_an_editorial_choice_on_the_same_days(self) -> None:
        a = self.paid()
        b = slot(page="home", app="com.example.Paid", start="2026-12-03")
        self.assertTrue(self.errors([a, b]))
        b_after = slot(page="home", app="com.example.Paid", start="2026-12-08")
        self.assertEqual(self.errors([a, b_after]), [])

    def test_only_sponsored_slots_carry_a_sponsor(self) -> None:
        self.assertTrue(self.errors([slot(sponsor=SPONSOR)]))

    def test_json_marks_paid_slot_as_ad_with_sponsor(self) -> None:
        showcase = {"sponsored_enabled": True, "slot": [self.paid(), slot(page="music", app="org.musescore.MuseScore")]}
        out = build_store.build(showcase, self.sections)
        paid = [s for s in out["slots"] if s["kind"] == "sponsored"]
        free = [s for s in out["slots"] if s["kind"] != "sponsored"]
        self.assertTrue(paid and all(s.get("label") == "ad" and s["sponsor"]["payer"] for s in paid))
        self.assertTrue(free and all("label" not in s and "sponsor" not in s for s in free))


class GnomeSoftwareSections(unittest.TestCase):
    """vilna-store-sections.py makes GNOME Software show the store's sections (stage 4а)."""

    def test_copy_in_gnome_software_matches(self) -> None:
        # The gnome-software package builds from its own copy (OBS packages
        # see only their own files); it must not drift from the original.
        self.assertEqual((GS_DIR / "vilna-store-sections.toml").read_bytes(),
                         (STORE_DIR / "sections.toml").read_bytes())

    def test_every_section_but_other_becomes_a_category(self) -> None:
        sections = store_sections.load_sections(STORE_DIR / "sections.toml")
        ids = [s["id"] for s in build_store.load(STORE_DIR / "sections.toml")["section"]]
        self.assertEqual([s["id"] for s in sections], [i for i in ids if i != build_store.OTHER])

    def test_tile_text_reads_on_every_colour(self) -> None:
        for s in store_sections.load_sections(STORE_DIR / "sections.toml"):
            for color in s["colors"]:
                dark = store_sections.darken(color)
                ratio = store_sections.contrast(1.0, store_sections.luminance(dark))
                self.assertGreaterEqual(ratio, store_sections.MIN_CONTRAST, (s["id"], color, dark))
                self.assertLessEqual(store_sections.luminance(dark), store_sections.luminance(color))

    def test_too_many_categories_for_gnome_software(self) -> None:
        data = build_store.load(STORE_DIR / "sections.toml")
        data["section"][0]["categories"] = [f"Cat{n}" for n in range(store_sections.FDO_CATS_MAX + 1)]
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "sections.toml"
            path.write_text(_toml(data), encoding="utf-8")
            with self.assertRaises(SystemExit):
                store_sections.load_sections(path)

    def test_side_panel_is_named_in_every_main_language(self) -> None:
        # A language added to the store's name but not to the panel's
        # accessible name would fail the build in %prep.
        self.assertEqual(set(store_sections.SECTIONS_LABEL), set(store_sections.LANGUAGES))

    def test_featured_shows_only_the_picks_of_its_own_section(self) -> None:
        # Boxes is a development pick with the Flathub category Emulator,
        # which belongs to «Ігри»; it must not land under «Ігри → Вибране».
        sys.path.insert(0, str(PICKS.parent))
        import build_picks
        data = build_picks.load(PICKS)
        boxes = next(a for a in data["app"] if a["id"] == "org.gnome.Boxes")
        boxes_mark = build_picks.pick_category(boxes["category"])
        sections = store_sections.load_sections(STORE_DIR / "sections.toml")
        games = next(s for s in sections if s["id"] == "games")
        self.assertIn("Emulator", games["categories"])
        featured = store_sections.c_map(games).split('"featured"')[1]
        self.assertNotIn(f'"{boxes_mark}"', featured)
        self.assertIn(f'"{build_picks.pick_category("games")}"', featured)
        for cat in games["categories"]:
            self.assertNotIn(f'"{cat}::Featured"', featured)

    def test_po_name_only_where_vilna_has_one(self) -> None:
        entry = '#: src/gs-shell.ui:35\nmsgid "Software"\nmsgstr "{}"\n\nmsgctxt "x"\nmsgid "Software"\nmsgstr "y"\n'
        with tempfile.TemporaryDirectory() as tmp:
            uk, ja = Path(tmp) / "uk.po", Path(tmp) / "ja.po"
            uk.write_text(entry.format("Програми"), encoding="utf-8")
            ja.write_text(entry.format("ソフトウェア"), encoding="utf-8")
            store_sections.po_set_name(uk)
            store_sections.po_set_name(ja)
            self.assertIn('msgid "Store"\nmsgstr "Крамниця"', uk.read_text(encoding="utf-8"))
            self.assertIn('msgid "Store"\nmsgstr "ソフトウェア"', ja.read_text(encoding="utf-8"))
            # The string with a context is another one and stays.
            self.assertIn('msgctxt "x"\nmsgid "Software"', uk.read_text(encoding="utf-8"))


class Covers(unittest.TestCase):
    """The shipped covers (the designer's SVG) and covers.py (sketches only)."""

    def test_every_section_ships_a_light_and_a_dark_cover_listed_in_the_spec(self) -> None:
        sections = build_store.load(STORE_DIR / "sections.toml")["section"]
        spec = (STORE_DIR / "vilna-store-content.spec").read_text(encoding="utf-8")
        for s in sections:
            for theme in ("light", "dark"):
                name = f"{s['id']}-{theme}.svg"
                svg = (STORE_DIR / name).read_text(encoding="utf-8")
                self.assertIn('viewBox="0 0 1200 400"', svg, name)
                # A raster or a font would not scale and would not be ours to ship.
                self.assertNotIn("<image", svg, name)
                self.assertNotIn("<text", svg, name)
                self.assertIn(name, spec, name)


    def test_every_section_has_a_motif_and_readable_text(self) -> None:
        sections = build_store.load(STORE_DIR / "sections.toml")["section"]
        self.assertEqual(covers.check(sections), [])

    def test_a_new_section_without_a_motif_is_refused(self) -> None:
        sections = copy.deepcopy(build_store.load(STORE_DIR / "sections.toml")["section"])
        sections[0]["id"] = "astronomy"
        self.assertTrue(any("astronomy" in e for e in covers.check(sections)))


def _toml(data: dict) -> str:
    """Enough TOML for sections.toml: [[section]] with strings and lists."""
    def val(v):
        if isinstance(v, list):
            return "[" + ", ".join(json.dumps(x, ensure_ascii=False) for x in v) + "]"
        return json.dumps(v, ensure_ascii=False)
    out = []
    for s in data["section"]:
        out.append("[[section]]")
        out += [f"{k} = {val(v)}" for k, v in s.items() if k != "title"]
        out.append("[section.title]")
        out += [f"{json.dumps(k)} = {val(v)}" for k, v in s["title"].items()]
    return "\n".join(out) + "\n"


class PrivacyMarksWiring(unittest.TestCase):
    """The privacy marks of the app page (ADR 0037 point 12, issue #618)."""

    def test_package_ships_and_tests_the_rules(self) -> None:
        spec = (GS_DIR / "gnome-software.spec").read_text(encoding="utf-8")
        for name in ("vilna-privacy.c", "vilna-privacy.h", "vilna-privacy-test.c"):
            self.assertTrue((GS_DIR / name).is_file(), name)
            self.assertIn(name, spec)
        self.assertIn("./vilna-privacy-test", spec)

    def test_every_rule_has_every_language(self) -> None:
        text = (GS_DIR / "vilna-privacy.c").read_text(encoding="utf-8")
        rules = re.findall(r'"([a-z0-9-]+)", VILNA_PRIVACY_\w+,\s*\{(.*?)\}', text, re.S)
        self.assertGreaterEqual(len(rules), 15)
        for rule_id, body in rules:
            words = dict(re.findall(r'\[VILNA_PRIVACY_(\w+)\] = "([^"]+)"', body))
            self.assertEqual(len(words), 15, rule_id)
            self.assertRegex(words["UK"], r"[а-яіїєґ]", rule_id)

    def test_page_patch_puts_the_marks_above_the_texts(self) -> None:
        source = (GS_DIR / "vilna-store-sections.py").read_text(encoding="utf-8")
        self.assertIn("vilna_showcase_privacy (self->app)", source)
        self.assertIn("'vilna-privacy.c'", source)


if __name__ == "__main__":
    unittest.main()
