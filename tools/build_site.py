#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Build the vilnaos.com pages in every site language.

    python3 tools/build_site.py           # write site/public
    python3 tools/build_site.py --check   # fail if site/public is out of date

Sources live in site/src: pages/*.html are the page bodies, layout.html wraps
them, and i18n/<lang>.json holds the text for each language (ADR 0009).
English is the default and is served from the root; every other language
lives under /<lang>/. The output is plain HTML committed to site/public, so
the host publishes it as it is, with no build step there.

`{{name}}` in a page, the layout or a string is replaced by a string from the
language's JSON or by a value the builder computes (URLs, the language menu).
An unknown name is an error, so a typo cannot reach the site.

Stdlib only, so it runs anywhere CI does.
"""

from __future__ import annotations

import html
import json
import re
import sys
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SRC = ROOT / "site" / "src"
PUBLIC = ROOT / "site" / "public"
BASE_URL = "https://vilnaos.com"
DEFAULT = "en"

# ADR 0009, in the order the language menu shows them.
LANGUAGES = {
    "en": "English",
    "uk": "Українська",
    "es": "Español",
    "pl": "Polski",
    "de": "Deutsch",
    "fr": "Français",
    "it": "Italiano",
    "ro": "Română",
    "cs": "Čeština",
    "lt": "Lietuvių",
}

# Guides that exist in docs/ in more than one language; the rest get English.
GUIDE_LANGS = {"uk", "es"}
REPO = "https://github.com/StDenis1980/VilnaOS"
# The site feedback form posts here (reports/docs/protocol.md, "Форма на сайті");
# site/public/_headers allows it in form-action.
FEEDBACK_ACTION = "https://reports.vilnaos.com/v1/feedback"

# The tester form on /alpha/ posts here.
TESTER_ACTION = "https://reports.vilnaos.com/v1/tester"

# page id -> (source body, path under the language root, extra <head> lines)
NOINDEX = '<meta name="robots" content="noindex">\n'
PAGES = {
    "home": ("home.html", "index.html", ""),
    "gloxi": ("gloxi.html", "gloxi/index.html", ""),
    "sandro": ("sandro.html", "sandro/index.html", ""),
    "ai": ("ai.html", "local-ai/index.html", ""),
    "features": ("features.html", "features/index.html", ""),
    "tinta-formats": ("tinta-formats.html", "tinta-formats/index.html", ""),
    "measurements": ("measurements.html", "measurements/index.html", ""),
    "privacy": ("privacy.html", "privacy/index.html", NOINDEX),
    "blavet": ("blavet.html", "blavet/index.html", NOINDEX),
    "alpha": ("alpha.html", "alpha/index.html", ""),
    # The reports server sends the tester form here.
    "alpha-thanks": ("alpha-thanks.html", "alpha/thanks/index.html", NOINDEX),
    "security": ("security.html", "security/index.html", NOINDEX),
    "trademarks": ("trademarks.html", "trademarks/index.html", NOINDEX),
    "feedback": ("feedback.html", "feedback/index.html", NOINDEX),
    # The reports server sends the site form here (reports/server/src/app.rs).
    "feedback-thanks": ("feedback-thanks.html", "feedback/thanks/index.html", NOINDEX),
    "404": ("404.html", "404.html", NOINDEX),
}

# Files besides the pages that the builder writes to site/public.
SITEMAP = "sitemap.xml"
LLMS = "llms.txt"  # copied from site/src/llms.txt (https://llmstxt.org/)
LICENSE_URL = "https://spdx.org/licenses/GPL-3.0-or-later.html"

FIELD = re.compile(r"\{\{(\w+)\}\}")
MAX_PASSES = 6  # layout > page > string > {{contact}} > its URL, with room to spare


class BuildError(Exception):
    pass


def lang_root(lang: str) -> str:
    return "/" if lang == DEFAULT else f"/{lang}/"


def page_url(lang: str, out: str) -> str:
    """Public path of a page: index.html files are served as their folder."""
    path = lang_root(lang) + out
    return path.removesuffix("index.html")


def load_strings() -> dict[str, dict[str, str]]:
    strings: dict[str, dict[str, str]] = {}
    for lang in LANGUAGES:
        path = SRC / "i18n" / f"{lang}.json"
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as err:
            raise BuildError(f"{path.relative_to(ROOT)}: {err}") from err
        if not isinstance(data, dict) or not all(
            isinstance(k, str) and isinstance(v, str) for k, v in data.items()
        ):
            raise BuildError(f"{path.relative_to(ROOT)}: must map names to strings")
        strings[lang] = data
    want = strings[DEFAULT].keys()
    for lang, data in strings.items():
        missing = sorted(want - data.keys())
        extra = sorted(data.keys() - want)
        if missing or extra:
            raise BuildError(f"i18n/{lang}.json: missing {missing}, unknown {extra}")
    return strings


def language_menu(current: str, page: str, out: str, label: str) -> str:
    items = []
    for lang, name in LANGUAGES.items():
        mark = ' aria-current="true"' if lang == current else ""
        href = lang_root(lang) if page == "404" else page_url(lang, out)
        items.append(
            f'      <li><a href="{href}" hreflang="{lang}" lang="{lang}"{mark}>{name}</a></li>'
        )
    return (
        f'<details class="langs">\n'
        f'    <summary aria-label="{html.escape(label)}: {LANGUAGES[current]}">'
        f"{LANGUAGES[current]}</summary>\n"
        f'    <ul>\n' + "\n".join(items) + "\n    </ul>\n  </details>"
    )


def head_links(page: str, out: str, lang: str) -> str:
    if page == "404":
        return ""
    lines = [f'<link rel="canonical" href="{BASE_URL}{page_url(lang, out)}">']
    for other in LANGUAGES:
        lines.append(
            f'<link rel="alternate" hreflang="{other}" href="{BASE_URL}{page_url(other, out)}">'
        )
    lines.append(
        f'<link rel="alternate" hreflang="x-default" href="{BASE_URL}{page_url(DEFAULT, out)}">'
    )
    return "\n".join(lines) + "\n"


# Pictures that link previews (messengers, social networks) show for a page,
# 1200 x 630 under site/public/assets/og/. The names in them are the same in
# every language, so one picture serves all ten.
SHARE_IMAGES = {"gloxi": "gloxi", "blavet": "blavet"}
SHARE_IMAGE_DEFAULT = "home"
SHARE_IMAGE_ALT = {"home": "Vilna OS", "gloxi": "Gloxi", "blavet": "Vilna Blavet"}


def share_meta(page: str, out: str, lang: str, title: str, description: str) -> str:
    """Open Graph lines for link previews; title and description are page text."""
    if page == "404":
        return ""
    image = SHARE_IMAGES.get(page, SHARE_IMAGE_DEFAULT)
    lines = [
        '<meta property="og:type" content="website">',
        '<meta property="og:site_name" content="Vilna OS">',
        f'<meta property="og:title" content="{title}">',
        f'<meta property="og:description" content="{description}">',
        f'<meta property="og:url" content="{BASE_URL}{page_url(lang, out)}">',
        f'<meta property="og:image" content="{BASE_URL}/assets/og/{image}.jpg">',
        '<meta property="og:image:width" content="1200">',
        '<meta property="og:image:height" content="630">',
        f'<meta property="og:image:alt" content="{SHARE_IMAGE_ALT[image]}">',
        '<meta name="twitter:card" content="summary_large_image">',
    ]
    return "\n".join(lines) + "\n"


def plain(text: str) -> str:
    """A catalogue string without markup, for structured data."""
    return html.unescape(re.sub(r"<[^>]+>", "", text))


def structured_data(page: str, lang: str, strings: dict[str, str]) -> str:
    """schema.org facts for search engines and AI assistants (JSON-LD).

    Only plain facts that the page itself states: names, what each thing
    is, licence, links. Browsers do not run it; check_site.py allows only
    this kind of <script> and checks that it is valid JSON.
    """
    if page not in ("home", "gloxi"):
        return ""
    home = BASE_URL + lang_root(lang)
    gloxi = BASE_URL + page_url(lang, PAGES["gloxi"][1])
    graph = [
        {
            "@type": "WebSite",
            "@id": f"{BASE_URL}/#website",
            "name": "Vilna OS",
            "url": f"{BASE_URL}/",
            "inLanguage": list(LANGUAGES),
        },
        {
            "@type": "SoftwareApplication",
            "@id": f"{BASE_URL}/#vilna-os",
            "name": "Vilna OS",
            "alternateName": "Vilna",
            "applicationCategory": "OperatingSystem",
            "operatingSystem": "Linux",
            "description": plain(strings["home_desc"]),
            "url": home,
            "license": LICENSE_URL,
            "isAccessibleForFree": True,
            "sameAs": [REPO],
        },
        {
            "@type": "SoftwareApplication",
            "@id": f"{BASE_URL}/gloxi/#gloxi",
            "name": "Gloxi",
            "applicationCategory": "UtilitiesApplication",
            "operatingSystem": "Linux (GNOME)",
            "description": plain(strings["gloxi_desc"]),
            "url": gloxi,
            "license": LICENSE_URL,
            "isAccessibleForFree": True,
            "isPartOf": {"@id": f"{BASE_URL}/#vilna-os"},
        },
    ]
    data = json.dumps(
        {"@context": "https://schema.org", "@graph": graph},
        ensure_ascii=False,
        indent=1,
    )
    # "</" would end the <script> element early.
    data = data.replace("</", "<\\/")
    return f'<script type="application/ld+json">\n{data}\n</script>\n'


def sitemap() -> str:
    """Every indexed page in every language, with its language twins."""
    lines = [
        '<?xml version="1.0" encoding="UTF-8"?>',
        "<!-- SPDX-License-Identifier: GPL-3.0-or-later -->",
        "<!-- Generated by tools/build_site.py; edit that, not this file. -->",
        '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9"'
        ' xmlns:xhtml="http://www.w3.org/1999/xhtml">',
    ]
    for page, (_source, out, head) in PAGES.items():
        if head == NOINDEX or page == "404":
            continue
        for lang in LANGUAGES:
            lines.append(f"  <url><loc>{BASE_URL}{page_url(lang, out)}</loc>")
            for other in LANGUAGES:
                lines.append(
                    f'    <xhtml:link rel="alternate" hreflang="{other}"'
                    f' href="{BASE_URL}{page_url(other, out)}"/>'
                )
            lines.append("  </url>")
    lines.append("</urlset>")
    return "\n".join(lines) + "\n"


# The states a feature on /features/ can be in (site/src/features.toml).
STATES = ("now", "off", "code", "wip")


def load_features() -> dict:
    """The feature list, checked: known states, and every source still exists."""
    path = SRC / "features.toml"
    try:
        data = tomllib.loads(path.read_text(encoding="utf-8"))
        entries = data["card"] + [row for group in data["group"] for row in group["rows"]]
        for entry in entries:
            if entry["state"] not in STATES:
                raise BuildError(f"features.toml: {entry['id']}: unknown state {entry['state']!r}")
            # The spare host checks out only site/ and tools/ (site/deploy/update.sh),
            # so the sources can be looked for only where the program is there.
            for source in entry["source"] if (ROOT / "gloxi").is_dir() else []:
                if not (ROOT / source).exists():
                    raise BuildError(f"features.toml: {entry['id']}: {source} does not exist")
    except (OSError, ValueError, KeyError, TypeError) as err:
        raise BuildError(f"site/src/features.toml: {err!r}") from err
    return data


def state_mark(state: str) -> str:
    return f'<span class="state state-{state}">{{{{st_{state}}}}}</span>'


def site_nav(lang: str, page: str) -> str:
    """The header menu: the same on every page that has one."""
    links = (
        ("features", page_url(lang, PAGES["features"][1]), "{{nav_features}}"),
        ("gloxi", page_url(lang, PAGES["gloxi"][1]), "{{nav_assistant}}"),
        ("sandro", page_url(lang, PAGES["sandro"][1]), "{{nav_safety}}"),
        ("faq", lang_root(lang) + "#faq", "{{nav_faq}}"),
    )
    items = [
        f'<a href="{href}"{" aria-current=" + chr(34) + "page" + chr(34) if page == key else ""}>{text}</a>'
        for key, href, text in links
    ]
    current = ' aria-current="page"' if page == "alpha" else ""
    items.append(
        f'<a class="cta" href="{page_url(lang, PAGES["alpha"][1])}"{current}>{{{{footer_alpha}}}}</a>'
    )
    return f'<nav class="site" aria-label="{{{{sections}}}}">{" ".join(items)}</nav>'


def features_html(data: dict) -> dict[str, str]:
    """The legends, cards and tables of /features/ and /gloxi/; texts stay {{fields}}."""

    out = {}
    for page, prefix in (("os", "features"), ("gloxi", "gloxi_features")):
        own = [c for c in data["card"] if c.get("page", "os") == page]
        groups = [g for g in data["group"] if g.get("page", "os") == page]
        used = {c["state"] for c in own} | {r["state"] for g in groups for r in g["rows"]}
        legend = [
            f"    <dt>{state_mark(s)}</dt><dd>{{{{st_{s}_d}}}}</dd>"
            for s in STATES
            if s in used
        ]
        cards = []
        for card in own:
            key = f"card_{card['id']}"
            say = ""
            if card.get("example", False):
                say = f'    <p class="say">{{{{features_say}}}} <strong>{{{{{key}_say}}}}</strong></p>\n'
            cards.append(
                f'  <details class="card situation">\n'
                f"    <summary><span>{{{{{key}_h}}}}</span> {state_mark(card['state'])}</summary>\n"
                f"{say}"
                f"    <p>{{{{{key}_p}}}}</p>\n"
                + (f"{{{{shot_{card['id']}}}}}" if "shot" in card else "")
                + "  </details>"
            )
        tables = []
        for group in groups:
            rows = "\n".join(
                f'      <tr><th scope="row">{{{{row_{row["id"]}}}}}</th><td>{state_mark(row["state"])}</td></tr>'
                for row in group["rows"]
            )
            tables.append(
                f'  <table class="bench features">\n'
                f"    <caption>{{{{group_{group['id']}}}}}</caption>\n"
                f'    <thead><tr><th scope="col">{{{{features_col_what}}}}</th>'
                f'<th scope="col">{{{{features_col_state}}}}</th></tr></thead>\n'
                f"    <tbody>\n{rows}\n    </tbody>\n  </table>"
            )
        out[f"{prefix}_legend"] = "\n".join(legend)
        out[f"{prefix}_cards"] = "\n".join(cards)
        out[f"{prefix}_tables"] = "\n".join(tables)
    return out


def shot_figures(data: dict, lang: str) -> dict[str, str]:
    """The screenshot of a card, only in the languages it was taken in."""
    out = {}
    for card in data["card"]:
        if "shot" not in card:
            continue
        shot = card["shot"]
        src = f"assets/features/{shot['name']}-{lang}.png"
        key = f"card_{card['id']}"
        out[f"shot_{card['id']}"] = (
            f'    <figure class="card-shot">\n'
            f'      <img src="/{src}" alt="{{{{{key}_shot_alt}}}}" width="{shot["width"]}" '
            f'height="{shot["height"]}" loading="lazy">\n'
            f"      <figcaption>{{{{{key}_shot_cap}}}}</figcaption>\n"
            f"    </figure>\n"
            if (PUBLIC / src).is_file()
            else ""
        )
    return out


def fill(text: str, values: dict[str, str], where: str) -> str:
    for _ in range(MAX_PASSES):
        if not FIELD.search(text):
            return text

        def one(m: re.Match[str]) -> str:
            if m.group(1) not in values:
                raise BuildError(f"{where}: unknown {{{{{m.group(1)}}}}}")
            return values[m.group(1)]

        text = FIELD.sub(one, text)
    raise BuildError(f"{where}: {{{{…}}}} nested too deep")


def render(lang: str, strings: dict[str, str]) -> dict[str, str]:
    layout = (SRC / "layout.html").read_text(encoding="utf-8")
    out_files: dict[str, str] = {}
    data = load_features()
    features = features_html(data) | shot_figures(data, lang)
    for page, (source, out, head) in PAGES.items():
        body = (SRC / "pages" / source).read_text(encoding="utf-8")
        values = dict(strings)
        values.update(features)
        values["site_nav"] = site_nav(lang, page)
        values.update(
            {
                f"mark_{card['id']}": state_mark(card["state"])
                for card in data["card"]
            }
        )
        values.update(
            lang=lang,
            home_url=lang_root(lang),
            gloxi_url=page_url(lang, PAGES["gloxi"][1]),
            sandro_url=page_url(lang, PAGES["sandro"][1]),
            ai_url=page_url(lang, PAGES["ai"][1]),
            privacy_url=page_url(lang, PAGES["privacy"][1]),
            features_url=page_url(lang, PAGES["features"][1]),
            measurements_url=page_url(lang, PAGES["measurements"][1]),
            tinta_formats_url=page_url(lang, PAGES["tinta-formats"][1]),
            feedback_url=page_url(lang, PAGES["feedback"][1]),
            security_url=page_url(lang, PAGES["security"][1]),
            trademarks_url=page_url(lang, PAGES["trademarks"][1]),
            feedback_action=FEEDBACK_ACTION,
            tester_action=TESTER_ACTION,
            tester_languages="\n".join(
                f'      <option value="{code}" lang="{code}"'
                f'{" selected" if code == lang else ""}>{name}</option>'
                for code, name in LANGUAGES.items()
            ),
            alpha_url=page_url(lang, PAGES["alpha"][1]),
            alpha_current=' aria-current="page"' if page == "alpha" else "",
            guide_url=f"{REPO}/blob/main/docs/getting-started"
            + (f".{lang}.md" if lang in GUIDE_LANGS else ".md"),
            repo_url=REPO,
            head_extra=head + head_links(page, out, lang) + structured_data(page, lang, strings),
            languages=language_menu(lang, page, out, strings["language"]),
            icon="/assets/gloxi.svg" if page == "gloxi" else "/assets/vilna-icon.svg",
            privacy_current=' aria-current="page"' if page == "privacy" else "",
            gloxi_current=' aria-current="page"' if page == "gloxi" else "",
            sandro_current=' aria-current="page"' if page == "sandro" else "",
            ai_current=' aria-current="page"' if page == "ai" else "",
            features_current=' aria-current="page"' if page == "features" else "",
            security_current=' aria-current="page"' if page == "security" else "",
            trademarks_current=' aria-current="page"' if page == "trademarks" else "",
            feedback_current=' aria-current="page"' if page == "feedback" else "",
        )
        # The page body may set the title, footer and navigation of the layout.
        parts = dict(re.findall(r"<!--\s*(\w+):\s*(.*?)\s*-->", body))
        values["title"] = parts.get("title", "Vilna OS")
        values["description"] = parts.get("description", "")
        values["nav"] = parts.get("nav", "")
        values["footer"] = parts.get("footer", "{{footer_base}}")
        values["head_extra"] += share_meta(
            page, out, lang, values["title"], values["description"]
        )
        values["main"] = re.sub(r"<!--\s*\w+:.*?-->\n?", "", body).rstrip("\n")
        where = f"{lang}/{source}"
        text = fill(layout, values, where)
        # Drop the indented blank line an empty {{nav}} leaves behind.
        text = re.sub(r"\n[ \t]+(?=\n)", "", text)
        out_files[lang_root(lang).lstrip("/") + out] = text
    return out_files


def build() -> dict[str, str]:
    strings = load_strings()
    files: dict[str, str] = {}
    for lang in LANGUAGES:
        files.update(render(lang, strings[lang]))
    files["_redirects"] = redirects()
    files[SITEMAP] = sitemap()
    try:
        files[LLMS] = (SRC / LLMS).read_text(encoding="utf-8")
    except OSError as err:
        raise BuildError(f"site/src/{LLMS}: {err}") from err
    return files


ACME_PATH = "/.well-known/acme-challenge/"
ACME_TARGET = "http://acme.vilnaos.com/.well-known/acme-challenge/"
CONFIG_FILES = ("_headers", "_redirects")


def redirects() -> str:
    lines = [
        "# Generated by tools/build_site.py; edit that, not this file.",
        "# English moved from /en/ to the root on 2026-11-03.",
        "/en/*  /:splat  301",
        # Let's Encrypt checks the spare host's certificate (HTTP-01) through
        # the main host: site/deploy/README.md, ADR 0032. "!" wins over files.
        f"{ACME_PATH}*  {ACME_TARGET}:splat  302!",
    ]
    # statichost reads these two files from public/ and would also serve them
    # as pages; "!" answers 404 although the file is there.
    lines += [f"/{name}  /404.html  404!" for name in CONFIG_FILES]
    for lang in LANGUAGES:
        if lang != DEFAULT:
            lines.append(f"/{lang}/*  /{lang}/404.html  404")
    lines.append("/*  /404.html  404")
    return "\n".join(lines) + "\n"


def generated_paths(public: Path) -> set[str]:
    """Files under public/ the builder owns: every page, _redirects, the sitemap and llms.txt."""
    owned = {"_redirects", SITEMAP, LLMS}
    for path in public.rglob("*.html"):
        owned.add(path.relative_to(public).as_posix())
    return owned


def main(argv: list[str]) -> int:
    check = "--check" in argv[1:]
    try:
        files = build()
    except (BuildError, OSError, UnicodeDecodeError) as err:  # a missing or broken page too
        print(f"build_site: {err}", file=sys.stderr)
        return 1
    stale = []
    for rel in sorted(generated_paths(PUBLIC) | files.keys()):
        path = PUBLIC / rel
        want = files.get(rel)
        try:
            have = path.read_bytes().decode("utf-8") if path.is_file() else None
        except (OSError, UnicodeDecodeError):
            have = "\0"  # not what the builder wrote: out of date, rewritten without --check
        if want == have:
            continue
        stale.append(rel)
        if check:
            continue
        if want is None:
            path.unlink()
        else:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(want, encoding="utf-8")
    if not check:
        for folder in sorted(PUBLIC.rglob("*"), reverse=True):
            if folder.is_dir() and not any(folder.iterdir()):
                folder.rmdir()
    if check and stale:
        for rel in stale:
            print(f"site/public/{rel} is out of date", file=sys.stderr)
        print("run: python3 tools/build_site.py", file=sys.stderr)
        return 1
    print(f"site built: {len(files) - 3} pages in {len(LANGUAGES)} languages"
          + (f", {len(stale)} changed" if stale and not check else ""))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
