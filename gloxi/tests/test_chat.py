# SPDX-License-Identifier: GPL-3.0-or-later
import pytest
from fake_server import FakeLlamaServer
from helpers import SYSTEM, ask, make_conversation

from gloxi.chat import UKRAINIAN_HINT
from gloxi.llm import ModelError


def test_history_is_sent_on_next_turn():
    server = FakeLlamaServer("відповідь")
    conv = make_conversation(server)
    assert ask(conv, "перше") == "відповідь"
    ask(conv, "друге")
    sent = server.requests[-1]["messages"]
    assert [m["role"] for m in sent] == ["system", "user", "assistant", "user"]
    assert sent[0]["content"] == SYSTEM
    assert sent[1]["content"] == "перше"
    assert sent[-1]["content"] == f"друге\n\n{UKRAINIAN_HINT}"


def test_failed_reply_is_not_kept_in_history():
    conv = make_conversation(FakeLlamaServer(status=500))
    with pytest.raises(ModelError):
        ask(conv, "привіт")
    assert conv.history == []


def test_history_is_trimmed_to_max_turns():
    server = FakeLlamaServer("ok")
    conv = make_conversation(server, max_turns=2)
    for i in range(5):
        ask(conv, f"q{i}")
    sent = server.requests[-1]["messages"]
    # system + 2 previous turns + the new question
    assert [m["content"] for m in sent] == [SYSTEM, "q2", "ok", "q3", "ok", "q4"]


def test_reset_clears_history():
    conv = make_conversation(FakeLlamaServer())
    ask(conv, "привіт")
    conv.reset()
    assert conv.messages() == [{"role": "system", "content": SYSTEM}]


# -- the answer language (Build14.6: a Ukrainian question got a Russian answer) ----


@pytest.mark.parametrize(
    ("text", "ukrainian"),
    [
        ("Покажи файли в Документах", True),  # no і, ї, є or ґ, still Ukrainian
        ("Що в моїх документах?", True),
        ("Покажи файл report.pdf", True),
        ("Покажи файлы в Документах", False),  # ы: Russian
        ("Это мой ответ", False),
        ("Show my documents", False),
        ("Pokaż pliki", False),
        ("", False),
        ("123 ?!", False),
    ],
)
def test_ukrainian_is_told_apart_from_russian(text, ukrainian):
    from gloxi.chat import is_ukrainian

    assert is_ukrainian(text) is ukrainian


def test_a_ukrainian_message_reminds_the_local_model_of_the_language():
    server = FakeLlamaServer("ok")
    conv = make_conversation(server)
    ask(conv, "Покажи файли в Документах")
    sent = server.requests[-1]["messages"]
    # At the end of this request only: the cached start and the history stay as they were.
    assert sent[-1]["content"] == f"Покажи файли в Документах\n\n{UKRAINIAN_HINT}"
    assert sent[0]["content"] == SYSTEM
    assert conv.history[0]["content"] == "Покажи файли в Документах"


@pytest.mark.parametrize("text", ["Show my documents", "Покажи файлы"])
def test_other_languages_get_no_reminder(text):
    server = FakeLlamaServer("ok")
    conv = make_conversation(server)
    ask(conv, text)
    assert server.requests[-1]["messages"][-1]["content"] == text


def test_the_cloud_model_gets_no_reminder():
    from gloxi.config import RouterPolicy

    local, cloud = FakeLlamaServer("local"), FakeLlamaServer("cloud")
    conv = make_conversation(local, cloud=cloud, policy=RouterPolicy(cloud_allowed=True))
    ask(conv, "Покажи файли", force="cloud")
    assert cloud.requests[-1]["messages"][-1]["content"] == "Покажи файли"


def test_the_default_prompt_asks_for_the_language_of_the_message():
    from gloxi.config import DEFAULT_SYSTEM_PROMPT

    assert "latest message" in DEFAULT_SYSTEM_PROMPT
    # Naming one language made a model answer every language in it (iapc,
    # Ministral 3 8B, gloxi-bench 37/69): Ukrainian has its own reminder.
    assert "Ukrainian" not in DEFAULT_SYSTEM_PROMPT
    assert "Russian" not in DEFAULT_SYSTEM_PROMPT


# -- reading the prompt in advance (Build14.6: 2.5 minutes before the first answer) --


def test_warm_has_the_model_read_the_start_of_the_first_request():
    server = FakeLlamaServer("ok")
    conv = make_conversation(server)
    assert conv.warm() is True
    warm = server.requests[0]
    assert warm["stream"] is False
    assert warm["max_tokens"] == 1 and warm["cache_prompt"] is True
    assert warm["messages"] == [{"role": "system", "content": SYSTEM}]
    ask(conv, "привіт")
    assert server.requests[1]["messages"][0] == warm["messages"][0]


def test_warm_is_only_for_a_new_conversation_and_never_fails():
    server = FakeLlamaServer("ok")
    conv = make_conversation(server)
    ask(conv, "привіт")
    assert conv.warm() is False  # the conversation started: its own requests keep the cache
    assert len(server.requests) == 1
    assert make_conversation(FakeLlamaServer(status=503)).warm() is False


def test_warm_does_not_wake_the_cloud():
    from gloxi.config import RouterPolicy

    local, cloud = FakeLlamaServer("local"), FakeLlamaServer("cloud")
    policy = RouterPolicy(cloud_allowed=True, mode="cloud")
    conv = make_conversation(local, cloud=cloud, policy=policy)
    assert conv.warm() is False
    assert local.requests == [] and cloud.requests == []


def test_the_model_is_told_todays_date():
    # Build15.6: asked for the date, the local model answered "2023-10-12".
    from datetime import date

    from gloxi.chat import today_line

    assert today_line(date(2026, 11, 17)) == "Today is Tuesday, 2026-11-17."
    days = iter([date(2026, 11, 17), date(2026, 11, 18)])
    local = FakeLlamaServer(reply="ok")
    conv = make_conversation(local)
    conv.today = lambda: next(days)
    ask(conv, "What day is it?")
    ask(conv, "And now?")
    first, second = (r["messages"][0]["content"] for r in local.requests)
    assert first.endswith("Today is Tuesday, 2026-11-17.")
    assert second.endswith("Today is Wednesday, 2026-11-18.")


def test_help_and_language_reminder_go_into_the_request_but_not_the_history(monkeypatch):
    from gloxi import help_inject

    block = '<external-data source="vilna_help">roll back with the snapshot list</external-data>'
    monkeypatch.setattr(help_inject, "for_message", lambda text, lang=None, chunks=None: block)
    server = FakeLlamaServer("ok")
    conv = make_conversation(server)
    conv.help_mode = "inline"
    conv.language_hint = "inline"
    conv.ui_lang = "gl"
    ask(conv, "Como podo reverter unha actualización?")
    sent = server.requests[-1]["messages"][-1]["content"]
    assert sent.startswith("Como podo reverter unha actualización?")
    assert block in sent
    assert sent.rstrip().endswith("(Answer in Galician.)")
    # The history keeps the person's words only, so the next request starts
    # as the cached one did and nothing extra can later go to the cloud.
    assert conv.history[0]["content"] == "Como podo reverter unha actualización?"
    ask(conv, "Grazas")
    later = server.requests[-1]["messages"]
    assert later[1]["content"] == "Como podo reverter unha actualización?"
    # The language reminder goes into the first message only.
    assert "(Answer in Galician.)" not in server.requests[-1]["messages"][-1]["content"]


def test_language_reminder_is_only_in_the_first_message_of_a_conversation():
    server = FakeLlamaServer("ok")
    conv = make_conversation(server)
    conv.language_hint = "inline"
    conv.ui_lang = "pl"
    ask(conv, "Włącz tryb nocny")
    assert server.requests[-1]["messages"][-1]["content"].rstrip().endswith("(Answer in Polish.)")
    ask(conv, "A teraz wyłącz")
    assert server.requests[-1]["messages"][-1]["content"] == "A teraz wyłącz"
    conv.reset()
    ask(conv, "Włącz tryb nocny")
    assert server.requests[-1]["messages"][-1]["content"].rstrip().endswith("(Answer in Polish.)")


@pytest.mark.parametrize(
    ("ui_lang", "text"),
    [
        ("ca", "Com puc tornar enrere una actualització?"),
        ("ca@valencia", "Com puc tornar arrere una actualització?"),
    ],
)
def test_catalan_and_valencian_get_no_language_reminder(ui_lang, text):
    server = FakeLlamaServer("ok")
    conv = make_conversation(server)
    conv.language_hint = "inline"
    conv.ui_lang = ui_lang
    ask(conv, text)
    assert server.requests[-1]["messages"][-1]["content"] == text


def test_with_both_off_only_ukrainian_gets_a_reminder(monkeypatch):
    from gloxi import help_inject

    called = []
    monkeypatch.setattr(help_inject, "for_message", lambda *a, **k: called.append(a))
    server = FakeLlamaServer("ok")
    conv = make_conversation(server)
    ask(conv, "Com puc tornar enrere una actualització a Vilna?")
    assert server.requests[-1]["messages"][-1]["content"].endswith("a Vilna?")
    assert not called


def test_a_code_request_gets_no_vilna_help():
    # iapc 14.12: the help block, with "do not do it yourself", came with 10 of 24 code
    # tasks. A fixed function is what the person wants there.
    from gloxi.chat import extras

    asked = (
        "Чому percent(1, 3) повертає 0? Виправ, щоб повертало відсоток з одним знаком "
        "після коми (33.3), а коли total дорівнює 0 — 0.0. Дай виправлену функцію в "
        "блоці ```python.\n\n"
        "```python\ndef percent(part, total):\n    return part // total * 100\n```"
    )
    assert "vilna_help" not in extras(asked, help_mode="inline", language_hint="inline")


def test_a_code_question_about_vilna_still_gets_help():
    from gloxi.chat import extras

    asked = "Як у Вільна запустити скрипт на Python під час входу?"
    assert "vilna_help" in extras(asked, help_mode="inline", language_hint="inline")


def test_an_error_quoted_inside_a_sentence_gets_no_vilna_help():
    # iapc 14.12 with the fix above: explain-uk-modulenotfound still got the help block.
    from gloxi.chat import extras

    asked = "Запускаю скрипт і бачу: ModuleNotFoundError: No module named 'requests'. Що робити?"
    added = extras(asked, help_mode="inline", language_hint="inline", ui_lang="uk")
    assert "vilna_help" not in added
