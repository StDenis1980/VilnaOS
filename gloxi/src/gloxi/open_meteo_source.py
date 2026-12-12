# SPDX-License-Identifier: GPL-3.0-or-later
"""Open-Meteo attribution for weather function results (D129).

The forecast client is not in main yet (that is D124). This module stamps the
required ``source`` field on a result and, when the flag is on, tells Gloxi
what to show the person. D124 can call ``stamp`` on a successful result.

The wording follows Open-Meteo's public licence page (read 5 December 2026):
data are CC BY 4.0, and a link to https://open-meteo.com/ must appear next to
the data, for example ``Weather data by Open-Meteo.com``. The field value
``Open-Meteo (CC BY 4.0)`` is the one this task asks the functions to carry.

The display hook is behind ``[tools] open_meteo_credit`` /
``GLOXI_OPEN_METEO_CREDIT``, off by default. Turn it on together with the
weather functions so the person sees the credit. The helper itself never
talks to the network.
"""

from __future__ import annotations

import os
from collections.abc import Mapping
from gettext import gettext as _
from typing import Any

from gloxi.i18n import N_

# Exact field the functions must carry, and the only value Gloxi will show.
SOURCE = "Open-Meteo (CC BY 4.0)"
HOMEPAGE = "https://open-meteo.com/"
LICENCE_URL = "https://creativecommons.org/licenses/by/4.0/"
# Official English wording from Open-Meteo's licence page, plus the field
# the task asks Gloxi to show. The homepage is the link they require.
CREDIT = N_("Weather data by Open-Meteo.com ({url}). Open-Meteo (CC BY 4.0).")

FLAG = "open_meteo_credit"
FLAG_ENV = "GLOXI_OPEN_METEO_CREDIT"
_TRUE = frozenset({"1", "true", "yes", "on"})


def attribution_links() -> tuple[str, str]:
    """The homepage Open-Meteo asks to link, and the CC BY 4.0 deed."""
    return (HOMEPAGE, LICENCE_URL)


def credit_line() -> str:
    """What the person should see next to the data, in the interface language."""
    return _(CREDIT).format(url=HOMEPAGE)


def stamp(result: Any) -> Any:
    """A copy of a successful result with ``source`` set.

    Only ``available is True`` is stamped: that is when Open-Meteo data is
    actually shown. Other values are returned unchanged. The input is not
    modified.
    """
    if not isinstance(result, dict):
        return result
    out = dict(result)
    if out.get("available") is True:
        out["source"] = SOURCE
    return out


def result_source(result: Any) -> str | None:
    """The attribution field, only when it is exactly ``SOURCE``."""
    if isinstance(result, Mapping) and result.get("source") == SOURCE:
        return SOURCE
    return None


def credit_enabled(
    env: Mapping[str, str] | None = None,
    settings: object | None = None,
) -> bool:
    """True only when the flag is on. Missing or unknown values are off.

    A given ``settings`` object wins. Otherwise the environment variable is
    read. With no ``env`` mapping and no variable, the config file is honoured
    once the D129 diff is applied; until then the flag stays off.
    """
    if settings is not None and hasattr(settings, FLAG):
        return getattr(settings, FLAG) is True
    if env is not None:
        if FLAG_ENV not in env:
            return False
        return str(env[FLAG_ENV]).strip().lower() in _TRUE
    if FLAG_ENV in os.environ:
        return str(os.environ[FLAG_ENV]).strip().lower() in _TRUE
    try:
        from gloxi.config import ConfigError, load_settings

        loaded = load_settings()
    except (ConfigError, OSError):
        return False
    return getattr(loaded, FLAG, False) is True


def decorate_card(
    card: Mapping[str, Any],
    result: Any,
    *,
    enabled: bool,
) -> dict[str, Any]:
    """A copy of the action card, with a trusted credit when the flag is on."""
    out = dict(card)
    if enabled and result_source(result):
        out["source"] = SOURCE
        out["credit"] = credit_line()
    return out


def detail_with_credit(card: Mapping[str, Any]) -> str:
    """The line the window can show on a done card.

    Only the exact ``source`` field is trusted. A forged ``credit`` string in
    the card is ignored; Gloxi always shows its own official line.
    """
    if card.get("source") != SOURCE:
        return ""
    return credit_line()


def shown(result: Any, *, enabled: bool) -> str:
    """What Gloxi shows the person for this result (empty when the flag is off)."""
    if not enabled or result_source(result) is None:
        return ""
    return credit_line()
