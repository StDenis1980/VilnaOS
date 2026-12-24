# SPDX-License-Identifier: Apache-2.0
"""Brave Search API: the person's own key, the request and the answer.

Every person uses their own key and accepts Brave's terms themselves: the
terms forbid sharing a key, so none is shipped with Vilna. The key is read
from GNOME Keyring (``secret-tool``) or ``VILNA_BRAVE_API_KEY``, never from
the command line, and goes only to ``api.search.brave.com``. Results are
not stored (the terms allow transient use only).
"""

from __future__ import annotations

import re
import subprocess
from collections.abc import Mapping
from typing import Any
from urllib.parse import quote, urlencode

HOST = "api.search.brave.com"
ENDPOINT = f"https://{HOST}/res/v1/web/search"
ENV_KEY = "VILNA_BRAVE_API_KEY"
KEY_HEADER = "X-Subscription-Token"
LOOKUP = ("secret-tool", "lookup", "service", "vilna-websearch", "provider", "brave")
_KEY = re.compile(r"^[A-Za-z0-9._~+/=-]{8,200}$")
# search_lang values of the API (its documentation, 2026-12-23).
LANGUAGES = frozenset(
    [
        "ar",
        "eu",
        "bn",
        "bg",
        "ca",
        "hr",
        "cs",
        "da",
        "nl",
        "en",
        "et",
        "fi",
        "fr",
        "gl",
        "de",
        "gu",
        "he",
        "hi",
        "hu",
        "is",
        "it",
        "kn",
        "ko",
        "lv",
        "lt",
        "ms",
        "ml",
        "mr",
        "nb",
        "pl",
        "pa",
        "ro",
        "ru",
        "sr",
        "sk",
        "sl",
        "es",
        "sv",
        "ta",
        "te",
        "th",
        "tr",
        "uk",
        "vi",
    ]
)
_SPECIAL = {"pt": "pt-pt", "pt-br": "pt-br", "ja": "jp", "en-gb": "en-gb", "zh": "zh-hans"}


def read_keyring() -> str:
    """The key the person stored with ``secret-tool``, or an empty string."""
    try:
        done = subprocess.run(LOOKUP, capture_output=True, text=True, timeout=10, check=False)
    except (OSError, subprocess.SubprocessError, UnicodeDecodeError):
        return ""
    return done.stdout if done.returncode == 0 else ""


def load_key(env: Mapping[str, str]) -> str:
    """A usable key, or an empty string."""
    key = str(env.get(ENV_KEY) or read_keyring()).strip()
    return key if _KEY.fullmatch(key) else ""


def search_lang(lang: str | None) -> str | None:
    """The API's code for a language tag, or None to leave it out."""
    if not lang:
        return None
    tag = lang.lower().replace("_", "-").split("@")[0]
    base = tag.split("-")[0]
    return _SPECIAL.get(tag) or _SPECIAL.get(base) or (base if base in LANGUAGES else None)


def search_url(query: str, lang: str | None, limit: int) -> str:
    params = [
        ("q", query),
        ("count", str(limit)),
        # The API's default country is the US.
        ("country", "ALL"),
        ("safesearch", "moderate"),
        ("text_decorations", "false"),
        ("result_filter", "web"),
    ]
    code = search_lang(lang)
    if code:
        params.append(("search_lang", code))
    return f"{ENDPOINT}?{urlencode(params, quote_via=quote)}"


def as_rows(data: Mapping[str, Any]) -> dict[str, Any]:
    """The answer in the shape ``client.parse_results`` reads."""
    web = data.get("web")
    if web is None and data.get("type") == "search":
        return {"results": []}  # nothing found
    rows = web.get("results") if isinstance(web, Mapping) else None
    if not isinstance(rows, list):
        return {}
    return {
        "results": [
            {
                "title": row.get("title"),
                "url": row.get("url"),
                "content": row.get("description"),
                "engine": "brave",
                "publishedDate": row.get("page_age"),
            }
            for row in rows
            if isinstance(row, Mapping)
        ]
    }
