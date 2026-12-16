# SPDX-License-Identifier: GPL-3.0-or-later
"""Where an answer is thought: this computer, the cloud with masking, or the cloud.

Gloxi's main difference from cloud assistants is that the person can see where
a message goes. Every answer gets one of three places, shown above it as words
(colour is only an extra) and set as a class on the caption:

``local``   the model runs on this computer, or on a server the person set up.
``masked``  the cloud model, and private data is replaced before it leaves.
``cloud``   the cloud model, and nothing is masked.
"""

from __future__ import annotations

from gettext import gettext as _
from typing import Literal

from gloxi.router import Route

Place = Literal["local", "masked", "cloud"]
PLACES: tuple[Place, ...] = ("local", "masked", "cloud")
THIS_COMPUTER = "this computer"  # Route.destination of a model on this computer


def place(route: Route, masks_cloud: bool) -> Place:
    if route.target == "local":
        return "local"
    return "masked" if masks_cloud else "cloud"


def label(route: Route, masks_cloud: bool) -> str:
    """The caption above an answer, in the person's language."""
    kind = place(route, masks_cloud)
    if kind == "local":
        if route.destination == THIS_COMPUTER:
            return _("On this computer")
        # A [local] address on another computer: say so, do not claim "here".
        return _("Local model on {host}").format(host=route.destination)
    if kind == "masked":
        return _("Cloud: {host}, masked").format(host=route.destination)
    return _("Cloud: {host}, not masked").format(host=route.destination)
