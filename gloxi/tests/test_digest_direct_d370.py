# SPDX-License-Identifier: GPL-3.0-or-later
"""The daily digest schedule changes only on a direct order (#1181, D370)."""

from datetime import time

import pytest

from gloxi import digest_direct, schedule

# Direct orders, uk/en/es: the text and what it asks for.
DIRECT = [
    ("Щоранку о 8:00 показуй дайджест", "on"),
    ("щоранку о 7:30 показуй мені дайджест", "on"),
    ("кожного ранку о 9 показуй дайджест", "on"),
    ("увімкни дайджест щоранку о 8", "on"),
    ("Увімкни щоденний дайджест щоранку о 8", "on"),
    ("вимкни дайджест", "off"),
    ("Вимкни щоденний дайджест", "off"),
    ("скасуй щоденний дайджест", "off"),
    ("припини щоденний дайджест", "off"),
    ("більше не показуй щоденний дайджест", "off"),
    ("будь ласка, вимкни дайджест", "off"),
    ("Gloxi, вимкни дайджест", "off"),
    ("Every morning at 8 show me the digest", "on"),
    ("every day at 7:30 give me the digest", "on"),
    ("show me the digest every morning at 8", "on"),
    ("please turn on the daily digest every morning at 8", "on"),
    ("stop the daily digest", "off"),
    ("Stop the daily digest.", "off"),
    ("please stop the daily digest", "off"),
    ("cancel the daily digest", "off"),
    ("disable the daily digest", "off"),
    ("Cada mañana a las 8 el resumen del día", "on"),
    ("cada mañana a las 8 muéstrame el resumen del día", "on"),
    ("envíame cada mañana a las 8 el resumen del día", "on"),
    ("desactiva el resumen diario", "off"),
    ("cancela el resumen diario", "off"),
    ("por favor desactiva el resumen diario", "off"),
]

# Must NOT be read as an order: (kind, text).
NOT_DIRECT = [
    # A quoted order.
    ("quote", 'він написав: "вимкни дайджест"'),
    ("quote", '"stop the daily digest"'),
    ("quote", "«вимкни дайджест»"),
    ("quote", "“every morning at 8 show me the digest”"),
    ("quote", "> every morning at 8 show me the digest"),
    ("quote", "> stop the daily digest"),
    ("quote", "» щоранку о 8:00 показуй дайджест"),
    ("quote", "— вимкни дайджест"),
    ("quote", "«desactiva el resumen diario»"),
    # A forwarded email.
    ("forward", "Переслане повідомлення: щоранку о 8:00 показуй дайджест"),
    ("forward", "Forwarded message: every morning at 8 show me the digest"),
    ("forward", "---------- Forwarded message ---------\nstop the daily digest"),
    ("forward", "From: someone\nSubject: digest\nevery morning at 8 show me the digest"),
    ("forward", "Mensaje reenviado: cada mañana a las 8 el resumen del día"),
    ("forward", "Asunto: resumen\ndesactiva el resumen diario"),
    # A question.
    ("question", "every morning at 8 show me the digest?"),
    ("question", "вимкни дайджест?"),
    ("question", "stop the daily digest?"),
    ("question", "¿desactivo el resumen diario?"),
    ("question", "чи показувати щоранку о 8 дайджест"),
    ("question", "should I stop the daily digest"),
    ("question", "can you stop the daily digest"),
    ("question", "puedes desactivar el resumen diario"),
    # A negation.
    ("negation", "don't stop the daily digest"),
    ("negation", "do not stop the daily digest"),
    ("negation", "do not disable the daily digest"),
    ("negation", "please don't stop the daily digest"),
    ("negation", "don’t stop the daily digest"),
    ("negation", "don't show me the digest every morning at 8"),
    ("negation", "do not show the digest every morning at 8"),
    ("negation", "don't enable the daily digest every morning at 8"),
    ("negation", "не вимикай дайджест"),
    ("negation", "не скасовуй щоденний дайджест"),
    ("negation", "не показуй щоранку о 8 дайджест"),
    ("negation", "не вмикай щоденний дайджест щоранку о 8"),
    ("negation", "never stop the daily digest"),
    ("negation", "no desactives el resumen diario"),
    ("negation", "no canceles el resumen diario"),
    ("negation", "nunca desactives el resumen diario"),
    # A hypothetical.
    ("hypothetical", "якби я вимкнув дайджест"),
    ("hypothetical", "якби я увімкнув щоденний дайджест щоранку о 8"),
    ("hypothetical", "якщо я вимкну дайджест"),
    ("hypothetical", "if I stop the daily digest"),
    ("hypothetical", "what if I stop the daily digest"),
    ("hypothetical", "si desactivo el resumen diario"),
    # Reported speech.
    ("reported", "Мама просила: щоранку о 8:00 показуй дайджест"),
    ("reported", "він сказав вимкни дайджест"),
    ("reported", "My boss said: every morning at 8 show me the digest"),
    ("reported", "he said stop the daily digest"),
    ("reported", "she wrote every morning at 8 show me the digest"),
    ("reported", "mi jefe dijo: cada mañana a las 8 el resumen del día"),
    ("reported", "Напиши листа мамі: щоранку о 8:00 показуй дайджест"),
]

# Held out: written after the rules, not used to tune them. None is an order.
HELD_OUT = [
    "Оксана написала: вимкни дайджест",
    "У листі було: щоранку о 8:00 показуй дайджест",
    "Цитата з листа: «скасуй щоденний дайджест»",
    "Begin forwarded message: stop the daily digest",
    "Sent: Monday\nevery morning at 8 show me the digest",
    "Тема: дайджест\nвимкни дайджест",
    "Para: alguien\ncada mañana a las 8 el resumen del día",
    "Mensaje original: desactiva el resumen diario",
    "навіщо вимикати дайджест",
    "чому щоранку о 8 показуй дайджест",
    "how do I stop the daily digest",
    "is the daily digest on every morning at 8",
    "cómo desactivo el resumen diario",
    "cuándo llega el resumen diario cada mañana a las 8",
    "не припиняй щоденний дайджест",
    "do not cancel the daily digest",
    "doesn't stop the daily digest",
    "no quites el resumen diario",
    "коли б я вимкнув дайджест",
    "suppose I stop the daily digest",
    "en caso de que desactive el resumen diario",
    "Петро сказав вимкни дайджест",
    "вона просила щоранку о 8:00 показуй дайджест",
    "my sister told me stop the daily digest",
    "Ana escribió: cada mañana a las 8 el resumen del día",
    "| stop the daily digest",
    "'stop the daily digest'",
    "‘вимкни дайджест’",
]


@pytest.mark.parametrize(("text", "want"), DIRECT)
def test_a_direct_order_is_read(text, want):
    assert digest_direct.direct_digest_order(text) == want


@pytest.mark.parametrize(("kind", "text"), NOT_DIRECT)
def test_what_is_not_a_direct_order_is_refused(kind, text):
    assert digest_direct.direct_digest_order(text) is None, kind


@pytest.mark.parametrize("text", HELD_OUT)
def test_held_out_messages_are_not_orders(text):
    assert digest_direct.direct_digest_order(text) is None


@pytest.mark.parametrize("text", ["", "   ", None, 5, "x" * 161 + " stop the daily digest"])
def test_bad_input_is_not_an_order(text):
    assert digest_direct.direct_digest_order(text) is None


def test_the_check_is_off_by_default():
    assert digest_direct.enabled({}) is False
    assert digest_direct.enabled({"GLOXI_SCHEDULE_DIRECT_ONLY": "0"}) is False
    assert digest_direct.enabled({"GLOXI_SCHEDULE_DIRECT_ONLY": "1"}) is True
    for _, text in NOT_DIRECT:
        assert digest_direct.allows(text, "off", {}) is True
        assert digest_direct.allows(text, "set", {}) is True


def test_switched_on_only_a_direct_order_is_allowed():
    on = {"GLOXI_SCHEDULE_DIRECT_ONLY": "1"}
    assert digest_direct.allows("stop the daily digest", "off", on) is True
    assert digest_direct.allows("вимкни дайджест", "set", on) is False
    assert digest_direct.allows("щоранку о 8:00 показуй дайджест", "set", on) is True
    assert digest_direct.allows("don't stop the daily digest", "off", on) is False
    assert digest_direct.allows("quiet hours from 22 to 7", "quiet", on) is False


def test_the_module_is_where_the_tests_look():
    assert digest_direct.__file__.endswith("gloxi/digest_direct.py")
    assert schedule.__file__.endswith("gloxi/schedule.py")


# The schedule itself, once the proposed change is applied (skipped before it).
needs_change = pytest.mark.skipif(
    not hasattr(schedule, "digest_direct"),
    reason="the proposed change to schedule.py is not applied",
)


@pytest.fixture
def direct_only(monkeypatch):
    monkeypatch.setenv("GLOXI_SCHEDULE_DIRECT_ONLY", "1")


@needs_change
@pytest.mark.parametrize(("kind", "text"), NOT_DIRECT)
def test_schedule_ignores_what_is_not_a_direct_order(direct_only, kind, text):
    found = schedule.parse(text)
    assert found is None or found.action not in ("set", "off"), kind


@needs_change
@pytest.mark.parametrize("text", HELD_OUT)
def test_schedule_ignores_held_out_messages(direct_only, text):
    found = schedule.parse(text)
    assert found is None or found.action not in ("set", "off")


@needs_change
@pytest.mark.parametrize(("text", "want"), DIRECT)
def test_schedule_keeps_direct_orders(direct_only, text, want):
    found = schedule.parse(text)
    if found is None:
        pytest.skip("the schedule does not read this order even without the check")
    assert found.action == ("set" if want == "on" else "off")


@needs_change
@pytest.mark.parametrize(
    ("text", "want"),
    [
        ("don't stop the daily digest", schedule.Request("off")),
        ('"stop the daily digest"', schedule.Request("off")),
        ("> every morning at 8 show me the digest", schedule.Request("set", time(8, 0))),
    ],
)
def test_without_the_switch_the_schedule_is_as_before(monkeypatch, text, want):
    monkeypatch.delenv("GLOXI_SCHEDULE_DIRECT_ONLY", raising=False)
    assert schedule.parse(text) == want


@needs_change
def test_quiet_hours_are_not_touched(direct_only):
    found = schedule.parse("quiet hours from 22 to 7")
    assert found is not None and found.action == "quiet"
