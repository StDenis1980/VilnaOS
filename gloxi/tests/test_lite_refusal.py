# SPDX-License-Identifier: GPL-3.0-or-later
"""Gloxi says that Sandro refused to go out, not that the sources are silent (#1197)."""

from __future__ import annotations

import pytest

from gloxi import lite_refusal
from gloxi.secretary import SAY
from gloxi.tools import ToolOutcome


def refused(operation: str, code: str = "denied_level") -> ToolOutcome:
    return ToolOutcome(operation, None, "denied", code, "", "{}")


def test_only_a_level_refusal_of_an_internet_action_is_explained() -> None:
    assert lite_refusal.applies(refused("news_headlines"))
    assert not lite_refusal.applies(refused("news_headlines", "denied_user"))
    assert not lite_refusal.applies(refused("delete"))


@pytest.mark.parametrize("lang", sorted(SAY))
def test_every_language_of_the_recipes_has_the_sentence(lang: str) -> None:
    assert lang in lite_refusal.SENTENCES
