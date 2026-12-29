#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Tests for tools/check_site_privacy.py (D303).

The fixtures are small made-up repositories with a site/ folder. Every host
in them is invented (cdn.example.org, tracker.example.net) or a well-known
public tracker host name used only as text. No network and no root are needed.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.dont_write_bytecode = True
ROOT = Path(__file__).resolve().parent.parent
TOOL = ROOT / "tools" / "check_site_privacy.py"
ENABLE_ENV = "VILNA_CHECK_SITE_PRIVACY"

PAGE = """<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<title>Example</title>
<link rel="canonical" href="https://vilnaos.com/">
<link rel="alternate" hreflang="uk" href="https://vilnaos.com/uk/">
<link rel="icon" href="/assets/icon.svg" type="image/svg+xml">
<link rel="stylesheet" href="/assets/site.css">
<script type="application/ld+json">
{"@context": "https://schema.org", "sameAs": ["https://github.com/example/repo"]}
</script>
</head>
<body>
<a class="skip" href="#main">Skip</a>
<img src="/assets/icon.svg" alt="" width="36" height="36">
<p>No cookies, analytics, counters, ads, embedded videos or social buttons.</p>
<p><a href="https://github.com/example/repo">Source</a> and
<a href="https://dl.example.org/repo/file">download</a>.</p>
<form class="feedback" method="post" action="https://reports.vilnaos.com/v1/feedback">
<input type="text" name="text">
</form>
</body>
</html>
"""

CSS = """/* no fonts or files from other hosts */
:root { --blue: #1f4fc2; }
.logo { background: url(/assets/icon.svg) no-repeat; }
.mark { fill: url(#grad); }
@media (max-width: 600px) { body { margin: 0; } }
"""

SVG = (
    '<svg xmlns="http://www.w3.org/2000/svg" xmlns:xlink="http://www.w3.org/1999/xlink" '
    'viewBox="0 0 64 64"><defs><linearGradient id="g"/></defs>'
    '<circle cx="26" cy="34" r="22" fill="url(#g)"/><use href="#g"/></svg>\n'
)

HEADERS = """*
    Content-Security-Policy: default-src 'none'; style-src 'self'; img-src 'self'; \
font-src 'self'; base-uri 'none'; form-action https://reports.vilnaos.com https://vilnaos.com
    Referrer-Policy: no-referrer
"""


def run(
    root: Path, *args: str, enable: bool = True, env_flag: str | None = None
) -> subprocess.CompletedProcess[str]:
    env = dict(os.environ)
    env.pop(ENABLE_ENV, None)
    if env_flag is not None:
        env[ENABLE_ENV] = env_flag
    cmd = [sys.executable, str(TOOL), "--root", str(root), *args]
    if enable:
        cmd.append("--enable")
    return subprocess.run(cmd, capture_output=True, text=True, env=env, timeout=120, check=False)


class Fixture(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp(prefix="d303-"))
        self.root = self.tmp / "repo"
        public = self.root / "site" / "public"
        (public / "assets").mkdir(parents=True)
        (self.root / "tools").mkdir()
        (public / "index.html").write_text(PAGE, encoding="utf-8")
        (public / "assets" / "site.css").write_text(CSS, encoding="utf-8")
        (public / "assets" / "icon.svg").write_text(SVG, encoding="utf-8")
        (public / "_headers").write_text(HEADERS, encoding="utf-8")
        self.page = public / "index.html"

    def tearDown(self) -> None:
        shutil.rmtree(self.tmp, ignore_errors=True)

    def edit(self, old: str, new: str, path: Path | None = None) -> None:
        target = path or self.page
        text = target.read_text(encoding="utf-8")
        self.assertIn(old, text)
        target.write_text(text.replace(old, new, 1), encoding="utf-8")

    def add(self, rel: str, text: str | bytes) -> Path:
        path = self.root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        if isinstance(text, bytes):
            path.write_bytes(text)
        else:
            path.write_text(text, encoding="utf-8")
        return path

    def allow(self, text: str) -> None:
        self.add("tools/site_privacy_allow.toml", text)

    def assert_clean(self, *args: str) -> None:
        result = run(self.root, *args)
        self.assertEqual(0, result.returncode, result.stdout + result.stderr)

    def assert_problem(self, rule: str, *args: str) -> str:
        result = run(self.root, *args)
        self.assertEqual(1, result.returncode, result.stdout + result.stderr)
        self.assertIn(rule, result.stderr)
        return result.stderr

    def assert_cannot_check(self, *args: str) -> str:
        result = run(self.root, *args)
        self.assertEqual(2, result.returncode, result.stdout + result.stderr)
        self.assertNotIn("Traceback", result.stderr)
        return result.stderr


class CleanSite(Fixture):
    def test_clean_fixture(self) -> None:
        self.assert_clean()

    def test_links_to_other_sites_are_navigation(self) -> None:
        self.edit(
            "</body>", '<a href="//example.net/x">x</a><a href="http://example.net/">y</a></body>'
        )
        self.assert_clean()

    def test_canonical_and_alternate_links_are_not_loads(self) -> None:
        self.edit('href="https://vilnaos.com/uk/"', 'href="https://example.net/uk/"')
        self.assert_clean()

    def test_structured_data_urls_are_not_loads(self) -> None:
        self.assert_clean()

    def test_first_party_subdomain_form(self) -> None:
        self.assert_clean()

    def test_data_and_mailto_urls(self) -> None:
        self.edit(
            "</body>",
            '<img src="data:image/gif;base64,R0lGODlhAQABAAAAACw=" alt="">'
            '<a href="mailto:someone@example.org">m</a></body>',
        )
        self.assert_clean()

    def test_svg_fragments_and_namespaces(self) -> None:
        self.assert_clean()

    def test_word_analytics_in_text_is_not_a_tracker(self) -> None:
        self.edit("</body>", "<p>We use no analytics and no cookies.</p></body>")
        self.assert_clean()

    def test_templates_in_site_src(self) -> None:
        self.add("site/src/layout.html", PAGE.replace("/assets/site.css", "{{css}}"))
        self.assert_clean()

    def test_real_repository_is_clean(self) -> None:
        result = subprocess.run(
            [sys.executable, str(TOOL), "--enable"],
            capture_output=True,
            text=True,
            timeout=120,
            check=False,
            cwd=ROOT,
        )
        self.assertEqual(0, result.returncode, result.stdout + result.stderr)


class Switch(Fixture):
    def test_off_by_default(self) -> None:
        result = run(self.root, enable=False)
        self.assertEqual(2, result.returncode)
        self.assertIn(ENABLE_ENV, result.stderr)

    def test_env_flag_turns_it_on(self) -> None:
        result = run(self.root, enable=False, env_flag="1")
        self.assertEqual(0, result.returncode, result.stderr)

    def test_env_flag_other_value_is_off(self) -> None:
        result = run(self.root, enable=False, env_flag="yes")
        self.assertEqual(2, result.returncode)

    def test_help(self) -> None:
        result = run(self.root, "--help", enable=False)
        self.assertEqual(0, result.returncode)
        self.assertIn("--enable", result.stdout)

    def test_unknown_option(self) -> None:
        result = run(self.root, "--no-such-option")
        self.assertEqual(2, result.returncode)

    def test_json_output(self) -> None:
        self.edit("</head>", '<script src="https://cdn.example.org/a.js"></script></head>')
        result = run(self.root, "--json")
        self.assertEqual(1, result.returncode)
        data = json.loads(result.stdout)
        self.assertEqual(1, data["exit_code"])
        self.assertTrue(any(f["rule"] == "third-party-resource" for f in data["findings"]))

    def test_json_when_off(self) -> None:
        result = run(self.root, "--json", enable=False)
        self.assertEqual(2, result.returncode)
        self.assertEqual(2, json.loads(result.stdout)["exit_code"])

    def test_bad_root(self) -> None:
        result = run(self.tmp / "missing")
        self.assertEqual(2, result.returncode)

    def test_bad_today(self) -> None:
        self.assert_cannot_check("--today", "yesterday")


LOADS = {
    "script_src": '<script src="https://cdn.example.org/a.js"></script>',
    "script_protocol_relative": '<script src="//cdn.example.org/a.js"></script>',
    "stylesheet": '<link rel="stylesheet" href="https://cdn.example.org/a.css">',
    "preload": '<link rel="preload" href="https://cdn.example.org/a.woff2" as="font">',
    "prefetch": '<link rel="prefetch" href="https://cdn.example.org/next.html">',
    "preconnect": '<link rel="preconnect" href="https://cdn.example.org">',
    "dns_prefetch": '<link rel="dns-prefetch" href="//cdn.example.org">',
    "modulepreload": '<link rel="modulepreload" href="https://cdn.example.org/m.js">',
    "manifest": '<link rel="manifest" href="https://cdn.example.org/app.webmanifest">',
    "icon": '<link rel="icon" href="https://cdn.example.org/favicon.ico">',
    "apple_touch_icon": '<link rel="apple-touch-icon" href="https://cdn.example.org/i.png">',
    "img_src": '<img src="https://cdn.example.org/p.png" alt="">',
    "img_srcset": '<img srcset="/a.png 1x, https://cdn.example.org/b.png 2x" alt="">',
    "img_protocol_relative": '<img src="//cdn.example.org/p.png" alt="">',
    "source_srcset": '<picture><source srcset="https://cdn.example.org/b.webp"></picture>',
    "iframe": '<iframe src="https://video.example.org/embed/1"></iframe>',
    "video": '<video src="https://cdn.example.org/v.mp4"></video>',
    "video_poster": '<video poster="https://cdn.example.org/p.jpg"></video>',
    "audio": '<audio src="https://cdn.example.org/a.ogg"></audio>',
    "track": '<video><track src="https://cdn.example.org/t.vtt"></video>',
    "object": '<object data="https://cdn.example.org/o.swf"></object>',
    "embed": '<embed src="https://cdn.example.org/e.pdf">',
    "input_image": '<input type="image" src="https://cdn.example.org/b.png">',
    "base": '<base href="https://cdn.example.org/">',
    "meta_refresh": '<meta http-equiv="refresh" content="0; url=https://cdn.example.org/">',
    "meta_refresh_upper": '<meta http-equiv="Refresh" content="5; URL=//cdn.example.org/">',
    "style_attr": '<p style="background: url(https://cdn.example.org/bg.png)">x</p>',
    "style_element": "<style>@import url('https://cdn.example.org/x.css');</style>",
    "og_image": '<meta property="og:image" content="https://cdn.example.org/og.jpg">',
    "uppercase_scheme": '<img src="HTTPS://CDN.EXAMPLE.ORG/p.png" alt="">',
    "tab_in_url": '<img src="ht\ttps://cdn.example.org/p.png" alt="">',
    "backslash_url": '<img src="https:\\\\cdn.example.org\\p.png" alt="">',
    "userinfo_trick": '<img src="https://vilnaos.com@cdn.example.org/p.png" alt="">',
    "lookalike_host": '<img src="https://vilnaos.com.example.org/p.png" alt="">',
    "entity_encoded": '<img src="https&#58;//cdn.example.org/p.png" alt="">',
    "svg_image": '<svg><image href="https://cdn.example.org/i.png"/></svg>',
    "background_attr": '<body background="https://cdn.example.org/bg.png">',
}


class ThirdPartyLoads(Fixture):
    pass


def _load_test(snippet: str) -> object:
    def test(self: Fixture) -> None:
        self.edit("</head>", snippet + "</head>")
        err = self.assert_problem("third-party-resource")
        self.assertIn("site/public/index.html", err)

    return test


for _name, _snippet in LOADS.items():
    setattr(ThirdPartyLoads, f"test_load_{_name}", _load_test(_snippet))


class OtherFiles(Fixture):
    def test_css_import_url(self) -> None:
        self.add("site/public/assets/site.css", '@import url("https://cdn.example.org/a.css");\n')
        self.assert_problem("third-party-resource")

    def test_css_import_string(self) -> None:
        self.add("site/public/assets/site.css", "@import 'https://cdn.example.org/a.css';\n")
        self.assert_problem("third-party-resource")

    def test_css_font_url(self) -> None:
        self.add(
            "site/public/assets/site.css",
            "@font-face { font-family: X; src: url(https://cdn.example.org/x.woff2); }\n",
        )
        self.assert_problem("third-party-resource")

    def test_css_protocol_relative(self) -> None:
        self.add("site/public/assets/site.css", "body { background: url(//cdn.example.org/b) }\n")
        self.assert_problem("third-party-resource")

    def test_css_commented_url_is_ignored(self) -> None:
        self.add(
            "site/public/assets/site.css",
            "/* url(https://cdn.example.org/b) */\nbody { margin: 0 }\n",
        )
        self.assert_clean()

    def test_svg_use_external(self) -> None:
        self.add(
            "site/public/assets/icon.svg",
            '<svg xmlns="http://www.w3.org/2000/svg"><use xlink:href="https://cdn.example.org/s.svg#a"/></svg>',
        )
        self.assert_problem("third-party-resource")

    def test_svg_style_url(self) -> None:
        self.add(
            "site/public/assets/icon.svg",
            '<svg xmlns="http://www.w3.org/2000/svg"><style>rect{fill:url(https://cdn.example.org/p.svg#a)}</style></svg>',
        )
        self.assert_problem("third-party-resource")

    def test_svg_xml_stylesheet(self) -> None:
        self.add(
            "site/public/assets/icon.svg",
            '<?xml-stylesheet href="https://cdn.example.org/s.css"?>\n<svg xmlns="http://www.w3.org/2000/svg"/>',
        )
        self.assert_problem("third-party-resource")

    def test_svg_link_is_navigation(self) -> None:
        self.add(
            "site/public/assets/icon.svg",
            '<svg xmlns="http://www.w3.org/2000/svg">'
            '<a href="https://example.net/"><circle r="1"/></a></svg>',
        )
        self.assert_clean()

    def test_svg_entities_refused(self) -> None:
        self.add(
            "site/public/assets/icon.svg",
            '<!DOCTYPE svg [<!ENTITY a "b">]><svg xmlns="http://www.w3.org/2000/svg"/>',
        )
        self.assert_cannot_check()

    def test_js_fetch(self) -> None:
        self.add("site/public/assets/app.js", 'fetch("https://api.example.org/v1").then(r => r);\n')
        self.assert_problem("third-party-resource")

    def test_js_beacon(self) -> None:
        self.add("site/public/assets/app.js", "navigator.sendBeacon('//collect.example.org/b');\n")
        self.assert_problem("third-party-resource")

    def test_js_websocket(self) -> None:
        self.add("site/public/assets/app.js", "const s = new WebSocket('wss://ws.example.org/');\n")
        self.assert_problem("third-party-resource")

    def test_js_image_src(self) -> None:
        self.add("site/public/assets/app.js", "new Image().src = 'https://t.example.org/p.gif';\n")
        self.assert_problem("third-party-resource")

    def test_js_xhr(self) -> None:
        self.add(
            "site/public/assets/app.js",
            "const x = new XMLHttpRequest(); x.open('GET', 'https://api.example.org/');\n",
        )
        self.assert_problem("third-party-resource")

    def test_js_local_only(self) -> None:
        self.add("site/public/assets/app.js", "fetch('/assets/data.json');\n")
        self.assert_clean()

    def test_form_external(self) -> None:
        self.edit(
            'action="https://reports.vilnaos.com/v1/feedback"',
            'action="https://forms.example.org/submit"',
        )
        self.assert_problem("third-party-form")

    def test_formaction_external(self) -> None:
        self.edit("</form>", '<button formaction="https://forms.example.org/x">x</button></form>')
        self.assert_problem("third-party-form")

    def test_ping_external(self) -> None:
        self.edit(
            '<a href="https://github.com/example/repo">',
            '<a ping="https://ping.example.org/p" href="https://github.com/example/repo">',
        )
        self.assert_problem("third-party-ping")

    def test_ping_first_party(self) -> None:
        self.edit(
            '<a href="https://github.com/example/repo">',
            '<a ping="https://vilnaos.com/p" href="https://github.com/example/repo">',
        )
        self.assert_clean()

    def test_csp_allows_other_host(self) -> None:
        self.edit(
            "img-src 'self'",
            "img-src 'self' https://cdn.example.org",
            self.root / "site" / "public" / "_headers",
        )
        self.assert_problem("third-party-resource")


class CookiesAndTrackers(Fixture):
    def test_document_cookie(self) -> None:
        self.add("site/public/assets/app.js", 'document.cookie = "seen=1";\n')
        self.assert_problem("cookie")

    def test_document_cookie_spaced(self) -> None:
        self.add("site/public/assets/app.js", "var c = document . cookie;\n")
        self.assert_problem("cookie")

    def test_cookie_store(self) -> None:
        self.add("site/public/assets/app.js", "cookieStore.set('a', 'b');\n")
        self.assert_problem("cookie")

    def test_set_cookie_header(self) -> None:
        self.edit(
            "Referrer-Policy: no-referrer",
            "Set-Cookie: session=abc; Secure",
            self.root / "site" / "public" / "_headers",
        )
        self.assert_problem("cookie")

    def test_set_cookie_in_deploy_config(self) -> None:
        self.add("site/deploy/site.caddy", 'example.org {\n\theader Set-Cookie "a=b"\n}\n')
        self.assert_problem("cookie")

    def test_meta_set_cookie(self) -> None:
        self.edit("</head>", '<meta http-equiv="Set-Cookie" content="a=b"></head>')
        self.assert_problem("cookie")

    def test_local_storage(self) -> None:
        self.add("site/public/assets/app.js", "localStorage.setItem('theme', 'dark');\n")
        self.assert_problem("client-storage")

    def test_session_storage(self) -> None:
        self.add("site/public/assets/app.js", "sessionStorage.clear();\n")
        self.assert_problem("client-storage")

    def test_indexed_db(self) -> None:
        self.add("site/public/assets/app.js", "indexedDB.open('db');\n")
        self.assert_problem("client-storage")

    def test_inline_script(self) -> None:
        self.edit("</body>", "<script>console.log(1)</script></body>")
        self.assert_problem("inline-script")

    def test_external_script_body_cookie(self) -> None:
        self.edit("</body>", "<script>document.cookie = 'x=1'</script></body>")
        err = self.assert_problem("cookie")
        self.assertIn("inline-script", err)

    def test_event_handler(self) -> None:
        self.edit("<body>", '<body onload="start()">')
        self.assert_problem("inline-handler")

    def test_javascript_url(self) -> None:
        self.edit("</body>", '<a href="javascript:void(0)">x</a></body>')
        self.assert_problem("inline-handler")

    def test_google_analytics_script(self) -> None:
        self.edit(
            "</head>",
            '<script async src="https://www.googletagmanager.com/gtag/js?id=G-XXXX"></script></head>',
        )
        err = self.assert_problem("tracker")
        self.assertIn("third-party-resource", err)

    def test_gtag_snippet(self) -> None:
        self.edit(
            "</body>", "<script>window.dataLayer = []; gtag('config', 'G-X');</script></body>"
        )
        self.assert_problem("tracker")

    def test_ga_js_snippet(self) -> None:
        self.add("site/public/assets/app.js", "ga('create', 'UA-XXXX-Y', 'auto');\n")
        self.assert_problem("tracker")

    def test_plausible(self) -> None:
        self.edit(
            "</head>", '<script defer src="https://plausible.io/js/script.js"></script></head>'
        )
        self.assert_problem("tracker")

    def test_matomo(self) -> None:
        self.add("site/public/assets/app.js", "_paq.push(['trackPageView']);\n")
        self.assert_problem("tracker")

    def test_meta_pixel(self) -> None:
        self.add("site/public/assets/app.js", "fbq('init', '1234');\n")
        self.assert_problem("tracker")

    def test_clarity(self) -> None:
        self.edit("</head>", '<script src="https://www.clarity.ms/tag/abc"></script></head>')
        self.assert_problem("tracker")

    def test_hotjar(self) -> None:
        self.add("site/public/assets/app.js", "h._hjSettings={hjid:1,hjsv:6};\n")
        self.assert_problem("tracker")

    def test_mixpanel(self) -> None:
        self.add("site/public/assets/app.js", "mixpanel.init('token');\n")
        self.assert_problem("tracker")

    def test_segment(self) -> None:
        self.add("site/public/assets/app.js", "analytics.load('writekey');\n")
        self.assert_problem("tracker")

    def test_sentry(self) -> None:
        self.add("site/public/assets/app.js", "Sentry.init({ dsn: 'x' });\n")
        self.assert_problem("tracker")

    def test_cloudflare_beacon(self) -> None:
        self.edit(
            "</body>",
            '<script defer src="https://static.cloudflareinsights.com/beacon.min.js"></script></body>',
        )
        self.assert_problem("tracker")

    def test_posthog(self) -> None:
        self.add("site/public/assets/app.js", "posthog.init('phc_x');\n")
        self.assert_problem("tracker")

    def test_amplitude(self) -> None:
        self.add("site/public/assets/app.js", "amplitude.init('key');\n")
        self.assert_problem("tracker")

    def test_intercom(self) -> None:
        self.add("site/public/assets/app.js", "window.intercomSettings = {app_id: 'x'};\n")
        self.assert_problem("tracker")

    def test_google_fonts(self) -> None:
        self.edit(
            "</head>",
            '<link rel="stylesheet" href="https://fonts.googleapis.com/css?family=X"></head>',
        )
        self.assert_problem("tracker")

    def test_tracker_in_structured_data(self) -> None:
        self.edit('"https://schema.org"', '"https://www.google-analytics.com"')
        self.assert_problem("tracker")

    def test_canvas_fingerprinting(self) -> None:
        self.add(
            "site/public/assets/app.js",
            "const c = document.createElement('canvas'); const d = c.getContext('2d');"
            " d.fillText('x', 1, 1); const f = c.toDataURL();\n",
        )
        self.assert_problem("tracker")


class Allowlist(Fixture):
    CDN = '<script src="https://cdn.example.org/a.js"></script>'

    def setUp(self) -> None:
        super().setUp()
        self.edit("</head>", self.CDN + "</head>")

    def test_host_allowed_with_reason(self) -> None:
        self.allow('[[allow]]\nhost = "cdn.example.org"\nreason = "test exception"\n')
        self.assert_clean()

    def test_subdomain_of_allowed_host(self) -> None:
        self.edit("https://cdn.example.org", "https://static.cdn.example.org")
        self.allow('[[allow]]\nhost = "cdn.example.org"\nreason = "test exception"\n')
        self.assert_clean()

    def test_url_prefix_allowed(self) -> None:
        self.allow('[[allow]]\nurl = "https://cdn.example.org/"\nreason = "test exception"\n')
        self.assert_clean()

    def test_other_host_not_allowed(self) -> None:
        self.allow('[[allow]]\nhost = "other.example.org"\nreason = "test exception"\n')
        self.assert_problem("third-party-resource")

    def test_path_limited_entry(self) -> None:
        self.allow(
            '[[allow]]\nhost = "cdn.example.org"\npath = "site/public/other.html"\n'
            'reason = "test exception"\n'
        )
        self.assertEqual(1, run(self.root).returncode)

    def test_rule_limited_entry(self) -> None:
        self.allow('[[allow]]\nhost = "cdn.example.org"\nrule = "cookie"\nreason = "x"\n')
        self.assert_problem("third-party-resource")

    def test_empty_reason(self) -> None:
        self.allow('[[allow]]\nhost = "cdn.example.org"\nreason = "  "\n')
        self.assert_problem("allowlist-invalid")

    def test_missing_reason(self) -> None:
        self.allow('[[allow]]\nhost = "cdn.example.org"\n')
        self.assert_problem("allowlist-invalid")

    def test_no_target(self) -> None:
        self.allow('[[allow]]\nreason = "nothing named"\n')
        self.assert_problem("allowlist-invalid")

    def test_unknown_key(self) -> None:
        self.allow('[[allow]]\nhost = "cdn.example.org"\nreason = "x"\nwhy = "y"\n')
        self.assert_problem("allowlist-invalid")

    def test_unknown_rule(self) -> None:
        self.allow('[[allow]]\nrule = "no-such-rule"\nreason = "x"\n')
        self.assert_problem("allowlist-invalid")

    def test_bad_host(self) -> None:
        self.allow('[[allow]]\nhost = "https://cdn.example.org/"\nreason = "x"\n')
        self.assert_problem("allowlist-invalid")

    def test_expired(self) -> None:
        self.allow('[[allow]]\nhost = "cdn.example.org"\nreason = "x"\nexpires = 2026-01-01\n')
        self.assert_problem("allowlist-expired", "--today", "2026-12-28")

    def test_expires_today_is_valid(self) -> None:
        self.allow('[[allow]]\nhost = "cdn.example.org"\nreason = "x"\nexpires = 2026-12-28\n')
        self.assert_clean("--today", "2026-12-28")

    def test_expires_string(self) -> None:
        self.allow('[[allow]]\nhost = "cdn.example.org"\nreason = "x"\nexpires = "2027-06-30"\n')
        self.assert_clean("--today", "2026-12-28")

    def test_bad_expires(self) -> None:
        self.allow('[[allow]]\nhost = "cdn.example.org"\nreason = "x"\nexpires = "soon"\n')
        self.assert_problem("allowlist-invalid")

    def test_broken_toml(self) -> None:
        self.allow("[[allow]\nhost =\n")
        self.assert_problem("allowlist-invalid")

    def test_unused_entry(self) -> None:
        self.allow(
            '[[allow]]\nhost = "cdn.example.org"\nreason = "x"\n'
            '[[allow]]\nhost = "gone.example.org"\nreason = "old"\n'
        )
        self.assert_problem("allowlist-unused")

    def test_first_party_in_toml(self) -> None:
        self.allow('first_party = ["cdn.example.org"]\n')
        self.assert_clean()

    def test_first_party_option(self) -> None:
        self.assert_clean("--first-party", "cdn.example.org")

    def test_explicit_missing_allow_file(self) -> None:
        self.assert_cannot_check("--allow", "tools/nope.toml")

    def test_allow_path_traversal(self) -> None:
        self.assert_cannot_check("--allow", "../outside.toml")

    def test_allow_absolute_path(self) -> None:
        self.assert_cannot_check("--allow", "/etc/hostname")

    def test_allow_symlink(self) -> None:
        outside = self.tmp / "outside.toml"
        outside.write_text("allow = []\n", encoding="utf-8")
        os.symlink(outside, self.root / "tools" / "site_privacy_allow.toml")
        self.assert_cannot_check()

    def test_repo_allow_file_is_valid(self) -> None:
        text = (ROOT / "tools" / "site_privacy_allow.toml").read_text(encoding="utf-8")
        self.assertIn("SPDX-License-Identifier: GPL-3.0-or-later", text)


class HostileInputs(Fixture):
    def test_missing_site(self) -> None:
        shutil.rmtree(self.root / "site")
        self.assert_cannot_check()

    def test_site_is_file(self) -> None:
        shutil.rmtree(self.root / "site")
        (self.root / "site").write_text("x", encoding="utf-8")
        self.assert_cannot_check()

    def test_no_html_pages(self) -> None:
        self.page.unlink()
        self.assert_problem("no-pages")

    def test_page_symlink_outside(self) -> None:
        outside = self.tmp / "outside.html"
        outside.write_text(PAGE, encoding="utf-8")
        self.page.unlink()
        os.symlink(outside, self.page)
        self.assert_cannot_check()

    def test_folder_symlink(self) -> None:
        outside = self.tmp / "outdir"
        outside.mkdir()
        os.symlink(outside, self.root / "site" / "public" / "linked")
        self.assert_cannot_check()

    def test_site_symlink(self) -> None:
        shutil.move(str(self.root / "site"), str(self.tmp / "realsite"))
        os.symlink(self.tmp / "realsite", self.root / "site")
        self.assert_cannot_check()

    def test_dangling_symlink(self) -> None:
        os.symlink("nowhere.html", self.root / "site" / "public" / "dangling.html")
        self.assert_cannot_check()

    def test_page_is_folder(self) -> None:
        self.page.unlink()
        self.page.mkdir()
        self.assert_cannot_check()

    def test_fifo(self) -> None:
        if not hasattr(os, "mkfifo"):
            self.skipTest("no FIFO on this system")
        os.mkfifo(self.root / "site" / "public" / "pipe.html")
        self.assert_cannot_check()

    def test_not_utf8(self) -> None:
        self.page.write_bytes(b"<html>\xff\xfe</html>")
        self.assert_cannot_check()

    def test_nul_bytes(self) -> None:
        self.page.write_bytes(b"<html>\x00</html>")
        self.assert_cannot_check()

    def test_utf16(self) -> None:
        self.page.write_bytes(PAGE.encode("utf-16"))
        self.assert_cannot_check()

    def test_utf8_bom_is_fine(self) -> None:
        self.page.write_bytes(b"\xef\xbb\xbf" + PAGE.encode("utf-8"))
        self.assert_clean()

    def test_too_large(self) -> None:
        self.page.write_bytes(b"<!--" + b"x" * (5 * 1024 * 1024) + b"-->")
        self.assert_cannot_check()

    def test_nested_too_deep(self) -> None:
        self.page.write_text("<div>" * 500 + "x" + "</div>" * 500, encoding="utf-8")
        self.assert_cannot_check()

    def test_many_open_angles(self) -> None:
        self.page.write_text("<" * 200000, encoding="utf-8")
        result = run(self.root)
        self.assertIn(result.returncode, (0, 1))

    def test_unclosed_comments(self) -> None:
        self.page.write_text("<!--" * 50000, encoding="utf-8")
        result = run(self.root)
        self.assertIn(result.returncode, (0, 1))

    def test_unreadable(self) -> None:
        if hasattr(os, "geteuid") and os.geteuid() == 0:
            self.skipTest("root reads every file")
        os.chmod(self.page, 0)
        try:
            self.assert_cannot_check()
        finally:
            os.chmod(self.page, 0o644)

    def test_control_characters_in_output_are_escaped(self) -> None:
        self.edit("</head>", '<img src="https://cdn.example.org/\x1b[31m.png"></head>')
        err = self.assert_problem("third-party-resource")
        self.assertNotIn("\x1b", err)

    def test_check_writes_nothing(self) -> None:
        def snapshot() -> dict[str, bytes]:
            return {
                str(p.relative_to(self.root)): p.read_bytes()
                for p in self.root.rglob("*")
                if p.is_file()
            }

        before = snapshot()
        run(self.root)
        self.assertEqual(before, snapshot())


if __name__ == "__main__":
    unittest.main()
