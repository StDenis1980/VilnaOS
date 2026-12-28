# SPDX-License-Identifier: GPL-3.0-or-later
"""The line under an answer: who wrote it and what was fetched from the internet (#833).

The caption above an answer (``gloxi.where``) is set before Gloxi answers, so
it says where the message was routed. This line is made after the answer, from
what really ran: the model calls the router made and the internet programs
that returned data. The model has no say in it. Nothing here talks to the
network.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from gettext import gettext as _

from gloxi.i18n import N_
from gloxi.tools import NEWS_TOOL, RATES_TOOL, SPEEDTEST_TOOL, WEATHER_TOOL, WEBSEARCH_TOOL
from gloxi.where import THIS_COMPUTER

# The programs whose data comes from a public service on the internet.
ONLINE: dict[str, str] = {
    WEATHER_TOOL: N_("weather (Open-Meteo)"),
    NEWS_TOOL: N_("news feeds"),
    RATES_TOOL: N_("exchange rates (ECB, National Bank of Ukraine)"),
    WEBSEARCH_TOOL: N_("web search"),
    SPEEDTEST_TOOL: N_("connection speed test"),
}


@dataclass(frozen=True)
class ModelUse:
    """One model that was asked while answering."""

    target: str  # "local" or "cloud"
    destination: str  # Route.destination


def _model_words(use: ModelUse) -> str:
    if use.target == "cloud":
        return _("Answer from the cloud model at {host}").format(host=use.destination)
    if use.destination == THIS_COMPUTER:
        return _("Answer from the model on this computer")
    return _("Answer from a local model on {host}").format(host=use.destination)


def line(models: Sequence[ModelUse], online: Sequence[str], *, asked_cloud: bool = False) -> str:
    """The line under one answer, in the interface language.

    ``asked_cloud``: the message was routed to the cloud (the caption says so).
    """
    used = list(dict.fromkeys(models))
    if used:
        parts = [_model_words(use) for use in used]
    elif asked_cloud:
        parts = [_("Answer from Gloxi itself, no language model: nothing went to the cloud")]
    else:
        parts = [_("Answer from Gloxi itself, without a language model")]
    sources = [_(ONLINE[tool]) for tool in dict.fromkeys(online) if tool in ONLINE]
    if sources:
        parts.append(_("data from the internet: {sources}").format(sources=", ".join(sources)))
    return " · ".join(parts)
