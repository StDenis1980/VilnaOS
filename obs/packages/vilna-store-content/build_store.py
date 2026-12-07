#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Build the showcase of the Vilna store, «Крамниця» (ADR 0037).

Reads ``sections.toml`` (the sections of the side panel),
``showcase.toml`` (what the banners of the home page and of each section
show, in what order and when), ``texts.toml`` (the store's own words about
apps) and ``hidden.toml`` (the apps the store does
not show, ADR 0037 point 11). Writes ``showcase.json``, which the Vilna
patches of GNOME Software read (stage 4 of ADR 0037), and
``vilna-store-hidden.xml``, an AppStream catalog of
``merge="remove-component"`` entries that any GNOME Software reads from
``/usr/share/swcatalog/xml``. ``check`` validates the files without
writing anything.

The rules checked are those of ADR 0037: every section title in the 15
languages of ADR 0009; «Інші» (``other``) last and without categories, so
no program is ever left out; a ``vilna-pick`` slot only for an app of
«Рекомендовано Vilna» (``picks.toml``, ADR 0012); a ``sponsored`` slot
always with who advertises and who paid, never open-ended, at most one per
page on a day, its app never on an editorial or «Рекомендує Вільна» slot
on the same days; and no sponsored slot at all while ``sponsored_enabled``
is false. A text (point 6) has a hook and three reasons at least in
Ukrainian and English, and its trust marks agree with ``picks.toml``.

Standard library only (Python 3.11+): it runs inside the OBS build.
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import re
import sys
import tomllib
from pathlib import Path
from xml.sax.saxutils import escape

HERE = Path(__file__).resolve().parent

# The main languages of Vilna (ADR 0009).
LANGUAGES = (
    "uk", "en", "es", "pl", "de", "fr", "it", "ro", "cs", "lt",
    "ca", "ca@valencia", "gl", "eu", "pt",
)
# A banner headline needs at least these; the rest fall back to English.
HEADLINE_REQUIRED = ("uk", "en")

KINDS = ("editorial", "vilna-pick", "sponsored")
OTHER = "other"
HOME = "home"
FORMAT = 1

APP_ID = re.compile(r"^[A-Za-z_][\w-]*(\.[A-Za-z_][\w-]*){2,}$")
SECTION_ID = re.compile(r"^[a-z][a-z0-9-]*$")
COLOR = re.compile(r"^#[0-9A-Fa-f]{6}$")
CATEGORY = re.compile(r"^[A-Za-z0-9]+$")

SECTION_FIELDS = {"id", "colors", "categories", "title"}
SLOT_FIELDS = {"page", "position", "kind", "app", "start", "end", "headline", "sponsor"}
SPONSOR_FIELDS = {"name", "payer"}
HIDDEN_FIELDS = {"id", "reason", "decided"}
TEXT_FIELDS = {"id", "trust", "hook", "reasons"}
TRUST = ("free", "verified-author", "offline", "unofficial")
REASONS = 3
HIDDEN_XML = "vilna-store-hidden.xml"
HOME_XML = "vilna-store-home.xml"
# The mark that lets the store find the apps of the home banner: its query
# "deployment-featured" (GnomeSoftware::DeploymentFeatured) takes them from
# every catalog, whichever remote they come from.
HOME_MARK = "vilna-home"


def load(path: Path) -> dict:
    with path.open("rb") as f:
        return tomllib.load(f)


def picked_apps(picks: dict) -> set[str]:
    """The app ids of «Рекомендовано Vilna» (picks.toml of vilna-software-picks)."""
    return {a["id"] for a in picks.get("app", []) if isinstance(a, dict) and "id" in a}


def pick_sources(picks: dict) -> dict[str, str]:
    """app id -> where its build comes from (``source`` of picks.toml)."""
    return {a["id"]: a.get("source", "") for a in picks.get("app", []) if isinstance(a, dict) and "id" in a}


def _text(value) -> bool:
    return isinstance(value, str) and bool(value.strip())


def validate_texts(texts: dict, hidden: dict, sources: dict[str, str] | None) -> list[str]:
    """ADR 0037 point 6: the store's own words about an app."""
    errors = [f"texts.toml: unknown field {k!r}" for k in sorted(set(texts) - {"app"})]
    apps = texts.get("app", [])
    if not isinstance(apps, list):
        return errors + ["texts.toml: [[app]] must be a list"]
    hidden_ids = {a.get("id") for a in hidden.get("app", []) if isinstance(a, dict)}
    seen: set[str] = set()
    for n, app in enumerate(apps, start=1):
        where = f"text {n}"
        if not isinstance(app, dict):
            errors.append(f"{where}: not a table")
            continue
        app_id = app.get("id")
        if not isinstance(app_id, str) or not APP_ID.match(app_id):
            errors.append(f"{where}: bad app id")
            continue
        where = f"text {n} ({app_id})"
        errors += [f"{where}: unknown field {k!r}" for k in sorted(set(app) - TEXT_FIELDS)]
        if app_id in seen:
            errors.append(f"{where}: listed twice")
        seen.add(app_id)
        if app_id in hidden_ids:
            errors.append(f"{where}: the app is hidden (hidden.toml)")
        for field, good in (("hook", _text),
                            ("reasons", lambda v: isinstance(v, list) and len(v) == REASONS and all(map(_text, v)))):
            value = app.get(field)
            if not isinstance(value, dict):
                errors.append(f"{where}: no [app.{field}]")
                continue
            for lang in sorted(set(HEADLINE_REQUIRED) | set(value)):
                if lang not in LANGUAGES:
                    errors.append(f"{where}: {field} in a language outside ADR 0009: {lang}")
                elif not good(value.get(lang)):
                    errors.append(f"{where}: {field} has no proper {lang}"
                                  + (f" ({REASONS} sentences)" if field == "reasons" else ""))
        trust = app.get("trust")
        if not isinstance(trust, list) or not all(t in TRUST for t in trust) or len(set(trust)) != len(trust):
            errors.append(f"{where}: trust must be a list of {', '.join(TRUST)}")
            continue
        if sources is None:
            continue
        source = sources.get(app_id)
        if "free" in trust and source is None:
            errors.append(f"{where}: «free» only for apps of picks.toml, whose licence is checked")
        if "verified-author" in trust and source != "flathub-verified":
            errors.append(f"{where}: «verified-author» only for a verified Flathub author")
        if source == "flathub-community" and "unofficial" not in trust:
            errors.append(f"{where}: a Flathub community build is marked «unofficial»")
    return errors


def _date(value, where: str, errors: list[str]) -> dt.date | None:
    if isinstance(value, dt.date) and not isinstance(value, dt.datetime):
        return value
    if isinstance(value, str):
        try:
            return dt.date.fromisoformat(value)
        except ValueError:
            pass
    errors.append(f"{where}: not a date РРРР-ММ-ДД: {value!r}")
    return None


def validate_sections(data: dict) -> list[str]:
    errors: list[str] = []
    sections = data.get("section")
    if not isinstance(sections, list) or not sections:
        return ["sections.toml: no [[section]]"]
    seen_ids: set[str] = set()
    seen_categories: dict[str, str] = {}
    for i, s in enumerate(sections):
        where = f"section {i + 1}"
        if not isinstance(s, dict):
            errors.append(f"{where}: not a table")
            continue
        sid = s.get("id")
        if not isinstance(sid, str) or not SECTION_ID.match(sid) or sid == HOME:
            errors.append(f"{where}: bad id {sid!r}")
        else:
            where = f"section {sid}"
            if sid in seen_ids:
                errors.append(f"{where}: id repeats")
            seen_ids.add(sid)
        for key in sorted(set(s) - SECTION_FIELDS):
            errors.append(f"{where}: unknown field {key!r}")
        colors = s.get("colors")
        if not (isinstance(colors, list) and len(colors) == 2
                and all(isinstance(c, str) and COLOR.match(c) for c in colors)):
            errors.append(f"{where}: colors must be two #RRGGBB")
        cats = s.get("categories")
        if not isinstance(cats, list) or not all(isinstance(c, str) and CATEGORY.match(c) for c in cats):
            errors.append(f"{where}: categories must be a list of AppStream categories")
            cats = []
        for c in cats:
            if c in seen_categories:
                errors.append(f"{where}: category {c} is already in section {seen_categories[c]}")
            seen_categories[c] = str(sid)
        if sid == OTHER and cats:
            errors.append(f"{where}: «{OTHER}» takes what no other section takes, so it has no categories")
        if sid != OTHER and not cats:
            errors.append(f"{where}: only «{OTHER}» may have no categories")
        title = s.get("title")
        if not isinstance(title, dict):
            errors.append(f"{where}: no [section.title]")
        else:
            for lang in LANGUAGES:
                if not isinstance(title.get(lang), str) or not title[lang].strip():
                    errors.append(f"{where}: title has no {lang}")
            for lang in sorted(set(title) - set(LANGUAGES)):
                errors.append(f"{where}: title in a language outside ADR 0009: {lang}")
    last = sections[-1] if isinstance(sections[-1], dict) else {}
    if OTHER not in seen_ids:
        errors.append(f"sections.toml: no «{OTHER}» section, so a program could be left out")
    elif last.get("id") != OTHER:
        errors.append(f"sections.toml: «{OTHER}» must be the last section")
    return errors


def section_for(categories, sections: list[dict]) -> str:
    """The section of an app with these AppStream categories: the first in
    the order of sections.toml that shares one, else «other»."""
    have = {c for c in (categories or []) if isinstance(c, str)}
    for s in sections:
        if have & set(s.get("categories", [])):
            return s["id"]
    return OTHER


def _overlaps(a: tuple, b: tuple) -> bool:
    a0, a1 = a
    b0, b1 = b
    return a0 <= (b1 or dt.date.max) and b0 <= (a1 or dt.date.max)


def validate_showcase(showcase: dict, sections: dict, picks: set[str] | None) -> list[str]:
    errors: list[str] = []
    pages = {HOME} | {s.get("id") for s in sections.get("section", []) if isinstance(s, dict)}
    enabled = showcase.get("sponsored_enabled", False)
    if not isinstance(enabled, bool):
        errors.append("showcase.toml: sponsored_enabled must be true or false")
        enabled = False
    for key in sorted(set(showcase) - {"sponsored_enabled", "slot"}):
        errors.append(f"showcase.toml: unknown field {key!r}")
    slots = showcase.get("slot", [])
    if not isinstance(slots, list):
        return errors + ["showcase.toml: [[slot]] must be an array of tables"]
    good: list[dict] = []
    positions: dict[tuple, int] = {}
    for i, s in enumerate(slots):
        where = f"slot {i + 1}"
        if not isinstance(s, dict):
            errors.append(f"{where}: not a table")
            continue
        for key in sorted(set(s) - SLOT_FIELDS):
            errors.append(f"{where}: unknown field {key!r}")
        page, kind, app = s.get("page"), s.get("kind"), s.get("app")
        where = f"slot {i + 1} ({page}, {app})"
        ok = True
        if page not in pages:
            errors.append(f"{where}: no such page; use «{HOME}» or a section id")
            ok = False
        if kind not in KINDS:
            errors.append(f"{where}: kind must be one of {', '.join(KINDS)}")
            ok = False
        if not isinstance(app, str) or not APP_ID.match(app):
            errors.append(f"{where}: bad app id")
            ok = False
        pos = s.get("position")
        if not isinstance(pos, int) or isinstance(pos, bool) or pos < 1:
            errors.append(f"{where}: position must be a whole number from 1")
            ok = False
        start = _date(s.get("start"), where, errors)
        end = _date(s["end"], where, errors) if "end" in s else None
        if start is None or ("end" in s and end is None):
            ok = False
        elif end is not None and end < start:
            errors.append(f"{where}: ends before it starts")
            ok = False
        headline = s.get("headline")
        if not isinstance(headline, dict):
            errors.append(f"{where}: no [slot.headline]")
        else:
            for lang in HEADLINE_REQUIRED:
                if not isinstance(headline.get(lang), str) or not headline[lang].strip():
                    errors.append(f"{where}: headline has no {lang}")
            for lang in sorted(set(headline) - set(LANGUAGES)):
                errors.append(f"{where}: headline in a language outside ADR 0009: {lang}")
        sponsor = s.get("sponsor")
        if kind == "sponsored":
            if not enabled:
                errors.append(f"{where}: paid promotion is off (sponsored_enabled = false, ADR 0037 п. 8)")
            if not isinstance(sponsor, dict) or any(
                    not isinstance(sponsor.get(k), str) or not sponsor[k].strip() for k in SPONSOR_FIELDS):
                errors.append(f"{where}: a sponsored slot names who advertises and who paid ([slot.sponsor] name, payer)")
            elif set(sponsor) - SPONSOR_FIELDS:
                errors.append(f"{where}: unknown sponsor field {sorted(set(sponsor) - SPONSOR_FIELDS)[0]!r}")
            if "end" not in s:
                errors.append(f"{where}: a sponsored slot has an end date")
        elif sponsor is not None:
            errors.append(f"{where}: only a sponsored slot has a sponsor")
        if kind == "vilna-pick" and picks is not None and app not in picks:
            errors.append(f"{where}: not in «Рекомендовано Vilna» (picks.toml)")
        if ok:
            span = (start, end)
            for (p, q, other_span), j in positions.items():
                if p == page and q == pos and _overlaps(span, other_span):
                    errors.append(f"{where}: position {pos} is taken on {page} by slot {j + 1}")
            positions[(page, pos, span)] = i
            good.append({"i": i, "page": page, "kind": kind, "app": app, "span": span})
    for a in good:
        if a["kind"] != "sponsored":
            continue
        for b in good:
            if b["i"] <= a["i"] and b["kind"] == "sponsored":
                continue
            if not _overlaps(a["span"], b["span"]):
                continue
            if b["kind"] == "sponsored" and b["page"] == a["page"]:
                errors.append(f"slot {b['i'] + 1}: a second sponsored slot on {a['page']} on the same days as slot {a['i'] + 1}")
            if b["kind"] != "sponsored" and b["app"] == a["app"]:
                errors.append(f"slot {b['i'] + 1}: {a['app']} is paid for on these days (slot {a['i'] + 1}), "
                              "so it is not chosen by the editors or recommended by Vilna")
    return errors


def validate_hidden(hidden: dict, showcase: dict, picks: set[str] | None) -> list[str]:
    """ADR 0037 point 11: each hidden app says why and when it was decided,
    and is never at the same time recommended or on a banner."""
    errors: list[str] = []
    on_banners = {s.get("app") for s in showcase.get("slot", []) if isinstance(s, dict)}
    seen: set[str] = set()
    apps = hidden.get("app", [])
    if not isinstance(apps, list):
        return ["hidden.toml: [[app]] must be a list"]
    for n, app in enumerate(apps, start=1):
        where = f"hidden app {n}"
        if not isinstance(app, dict):
            errors.append(f"{where}: not a table")
            continue
        missing, extra = HIDDEN_FIELDS - app.keys(), app.keys() - HIDDEN_FIELDS
        if missing:
            errors.append(f"{where}: missing {', '.join(sorted(missing))}")
            continue
        if extra:
            errors.append(f"{where}: unknown field {', '.join(sorted(extra))}")
        app_id = app["id"]
        if not isinstance(app_id, str) or not APP_ID.match(app_id):
            errors.append(f"{where}: id is not a reverse-DNS application id")
            continue
        where = f"hidden app {n} ({app_id})"
        if app_id in seen:
            errors.append(f"{where}: listed twice")
        seen.add(app_id)
        if not isinstance(app["reason"], str) or not app["reason"].strip():
            errors.append(f"{where}: reason is empty")
        if not isinstance(app["decided"], dt.date) or isinstance(app["decided"], dt.datetime):
            errors.append(f"{where}: decided must be a date (YYYY-MM-DD)")
        if picks is not None and app_id in picks:
            errors.append(f"{where}: also in «Рекомендовано Vilna» (picks.toml)")
        if app_id in on_banners:
            errors.append(f"{where}: also on a banner (showcase.toml)")
    return errors


def render_hidden(hidden: dict) -> str:
    lines = [
        '<?xml version="1.0" encoding="UTF-8"?>',
        "<!-- SPDX-License-Identifier: GPL-3.0-or-later -->",
        "<!-- Generated by build_store.py from hidden.toml; do not edit. -->",
        '<components version="1.0" origin="vilna-store-hidden">',
    ]
    for app in hidden.get("app", []):
        lines.append('  <component merge="remove-component">')
        lines.append(f"    <id>{escape(app['id'])}</id>")
        lines.append("  </component>")
    lines.append("</components>")
    return "\n".join(lines) + "\n"


def render_home(showcase: dict) -> str:
    """An AppStream catalog that marks the apps of every slot of the home
    page (merge="append"); which of them show today, in what order and with
    what headline, the store reads from showcase.json."""
    lines = [
        '<?xml version="1.0" encoding="UTF-8"?>',
        "<!-- SPDX-License-Identifier: GPL-3.0-or-later -->",
        "<!-- Generated by build_store.py from showcase.toml; do not edit. -->",
        '<components version="1.0" origin="vilna-store-home">',
    ]
    seen: set[str] = set()
    for slot in showcase.get("slot", []):
        if slot["page"] != HOME or slot["app"] in seen:
            continue
        seen.add(slot["app"])
        lines.append('  <component merge="append">')
        lines.append(f"    <id>{escape(slot['app'])}</id>")
        lines.append("    <custom>")
        lines.append(f'      <value key="GnomeSoftware::DeploymentFeatured">{HOME_MARK}</value>')
        lines.append("    </custom>")
        lines.append("  </component>")
    lines.append("</components>")
    return "\n".join(lines) + "\n"


def build(showcase: dict, sections: dict, texts: dict | None = None) -> dict:
    """The showcase.json the store reads: sections in order, slots sorted by
    page and position, dates as ISO strings, and the texts by app id."""
    out_sections = [{
        "id": s["id"],
        "title": {lang: s["title"][lang] for lang in LANGUAGES},
        "colors": list(s["colors"]),
        "categories": list(s["categories"]),
    } for s in sections["section"]]
    order = {s["id"]: n for n, s in enumerate(sections["section"], start=1)}
    order[HOME] = 0
    slots = []
    for s in sorted(showcase.get("slot", []), key=lambda s: (order[s["page"]], s["position"], str(s["start"]))):
        slot = {
            "page": s["page"],
            "position": s["position"],
            "kind": s["kind"],
            "app": s["app"],
            "start": str(s["start"]),
            "end": str(s["end"]) if "end" in s else None,
            "headline": {lang: s["headline"][lang] for lang in LANGUAGES if lang in s["headline"]},
        }
        if s["kind"] == "sponsored":
            slot["label"] = "ad"
            slot["sponsor"] = {"name": s["sponsor"]["name"], "payer": s["sponsor"]["payer"]}
        slots.append(slot)
    return {
        "format": FORMAT,
        "sponsored_enabled": bool(showcase.get("sponsored_enabled", False)),
        "sections": out_sections,
        "slots": slots,
        "texts": {a["id"]: {"hook": a["hook"], "reasons": a["reasons"], "trust": a["trust"]}
                  for a in (texts or {}).get("app", [])},
    }


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    p.add_argument("--sections", type=Path, default=HERE / "sections.toml")
    p.add_argument("--showcase", type=Path, default=HERE / "showcase.toml")
    p.add_argument("--hidden", type=Path, default=HERE / "hidden.toml")
    p.add_argument("--texts", type=Path, default=HERE / "texts.toml")
    p.add_argument("--picks", type=Path,
                   default=HERE.parent / "vilna-software-picks" / "picks.toml",
                   help="picks.toml of «Рекомендовано Vilna»")
    p.add_argument("--no-picks", action="store_true",
                   help="skip the «Рекомендовано Vilna» check of vilna-pick slots "
                        "(the OBS build has no picks.toml; CI runs the full check)")
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("check")
    b = sub.add_parser("build")
    b.add_argument("out", type=Path)
    args = p.parse_args(argv)
    try:
        sections = load(args.sections)
        showcase = load(args.showcase)
        hidden = load(args.hidden)
        texts = load(args.texts)
        picks_data = None if args.no_picks else load(args.picks)
        picks = None if picks_data is None else picked_apps(picks_data)
    except (OSError, tomllib.TOMLDecodeError) as e:
        print(f"build_store: {e}", file=sys.stderr)
        return 1
    errors = validate_sections(sections)
    errors += [] if errors else validate_showcase(showcase, sections, picks)
    errors += validate_hidden(hidden, showcase, picks)
    errors += validate_texts(texts, hidden, None if picks_data is None else pick_sources(picks_data))
    for e in errors:
        print(f"error: {e}", file=sys.stderr)
    if errors:
        return 1
    if args.cmd == "build":
        args.out.mkdir(parents=True, exist_ok=True)
        text = json.dumps(build(showcase, sections, texts), ensure_ascii=False, indent=1, sort_keys=True)
        (args.out / "showcase.json").write_text(text + "\n", encoding="utf-8")
        (args.out / HIDDEN_XML).write_text(render_hidden(hidden), encoding="utf-8")
        (args.out / HOME_XML).write_text(render_home(showcase), encoding="utf-8")
    n = len(showcase.get("slot", []))
    print(f"{len(sections['section'])} sections, {n} slots, {len(hidden.get('app', []))} hidden, "
          f"{len(texts.get('app', []))} texts: OK")
    return 0


if __name__ == "__main__":
    sys.exit(main())
