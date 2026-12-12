#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Tell search engines (Bing, Yandex, Seznam, Naver…) through IndexNow that
vilnaos.com pages changed, so they re-read them without waiting for a crawl.

    python3 tools/indexnow.py            # show what would be sent
    python3 tools/indexnow.py --send     # send every page of the sitemap
    python3 tools/indexnow.py --send https://vilnaos.com/gloxi/

The key is the name of the one ``site/public/<32 hex>.txt`` file, whose text
is the key itself (https://www.indexnow.org/documentation). It is public by
design: it only proves that the site asked. The URLs come from
``site/public/sitemap.xml`` (written by build_site.py) unless given.
Run it after the host has published the change, not before.

Stdlib only.
"""

from __future__ import annotations

import json
import re
import sys
import urllib.request
from pathlib import Path
from xml.etree import ElementTree

ROOT = Path(__file__).resolve().parent.parent
PUBLIC = ROOT / "site" / "public"
HOST = "vilnaos.com"
ENDPOINT = "https://api.indexnow.org/indexnow"
KEY_FILE = re.compile(r"^[0-9a-f]{32}\.txt$")
SITEMAP_NS = "{http://www.sitemaps.org/schemas/sitemap/0.9}"


class IndexNowError(Exception):
    pass


def find_key(public: Path) -> str:
    keys = sorted(p for p in public.iterdir() if KEY_FILE.match(p.name))
    if len(keys) != 1:
        raise IndexNowError(f"expected one <32 hex>.txt key file in {public}, found {len(keys)}")
    key = keys[0].read_text(encoding="utf-8").strip()
    if key != keys[0].stem:
        raise IndexNowError(f"{keys[0].name}: its text must be the key itself")
    return key


def sitemap_urls(sitemap: Path) -> list[str]:
    try:
        tree = ElementTree.parse(sitemap)
    except (OSError, ElementTree.ParseError) as err:
        raise IndexNowError(f"{sitemap}: {err}") from err
    return [loc.text.strip() for loc in tree.iter(f"{SITEMAP_NS}loc") if loc.text]


def payload(key: str, urls: list[str]) -> dict[str, object]:
    foreign = [u for u in urls if not u.startswith(f"https://{HOST}/")]
    if foreign:
        raise IndexNowError(f"not on https://{HOST}/: {', '.join(foreign)}")
    if not urls:
        raise IndexNowError("no URLs to send")
    return {
        "host": HOST,
        "key": key,
        "keyLocation": f"https://{HOST}/{key}.txt",
        "urlList": urls,
    }


def send(body: dict[str, object]) -> int:
    request = urllib.request.Request(
        ENDPOINT,
        data=json.dumps(body).encode("utf-8"),
        headers={"Content-Type": "application/json; charset=utf-8"},
        method="POST",
    )
    with urllib.request.urlopen(request, timeout=30) as response:
        return response.status


def main(argv: list[str]) -> int:
    args = argv[1:]
    do_send = "--send" in args
    urls = [a for a in args if a != "--send"]
    try:
        key = find_key(PUBLIC)
        body = payload(key, urls or sitemap_urls(PUBLIC / "sitemap.xml"))
        if not do_send:
            print(json.dumps(body, indent=1))
            print("dry run; add --send to send", file=sys.stderr)
            return 0
        status = send(body)
    except (IndexNowError, OSError) as err:
        print(f"indexnow: {err}", file=sys.stderr)
        return 1
    # 200: accepted; 202: accepted, key check pending.
    print(f"indexnow: {len(body['urlList'])} URLs, HTTP {status}")
    return 0 if status in (200, 202) else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv))
