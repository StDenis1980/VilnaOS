# SPDX-License-Identifier: GPL-3.0-or-later
import dataclasses
import json

from conftest import Env, FakeFiles

from sandro.confirm import Answer, Scripted
from sandro.mitos import verify
from sandro.policy import SessionState, weather_exception
from sandro.request import parse_request
from sandro.risk import Level


def request(env: Env, op: str, *paths, tool="org.vilna.mcp.files"):
    return parse_request(
        {
            "tool": tool,
            "operation": op,
            "reason": "the user asked",
            "resources": [env.uri(p) for p in paths],
            "arguments": {"path": str(paths[0]) if paths else "/", "text": "secret contents"},
        }
    )


def records(env: Env):
    return [json.loads(x) for x in env.config.journal_path.read_text().splitlines()]


def test_read_asks_once_then_uses_permission(tmp_path):
    env = Env(tmp_path, Answer.ALWAYS)
    s = SessionState()
    first = env.gate.handle(request(env, "read", env.docs / "a.txt"), s)
    assert first.allowed and first.code == "allowed"
    assert len(env.confirmer.questions) == 1
    second = env.gate.handle(request(env, "read", env.docs / "b.txt"), s)
    assert second.allowed and "permission" in second.message
    assert len(env.confirmer.questions) == 1
    assert len(env.files.calls) == 2


def test_user_says_no(env):
    out = env.gate.handle(request(env, "read", env.docs / "a.txt"), SessionState())
    assert not out.allowed and out.code == "denied_user"
    assert env.files.calls == []


def test_no_answer_in_time_is_not_a_no(tmp_path):
    # The window closed after the timeout (seen in a VM, 2026-11-14): denied,
    # but not reported as the person's "no".
    env = Env(tmp_path, Answer.TIMED_OUT)
    out = env.gate.handle(request(env, "read", env.docs / "a.txt"), SessionState())
    assert not out.allowed and out.code == "denied_timeout"
    assert env.files.calls == []


def test_a_question_nobody_saw_is_not_a_no_of_theirs(tmp_path):
    env = Env(tmp_path, Answer.FAILED)
    out = env.gate.handle(request(env, "read", env.docs / "a.txt"), SessionState())
    assert not out.allowed and out.code == "denied_error"
    assert env.files.calls == []


def test_unknown_tool_and_operation_are_denied(env):
    s = SessionState()
    out = env.gate.handle(request(env, "read", tool="org.example.none"), s)
    assert out.code == "denied_unknown"
    out = env.gate.handle(request(env, "chmod", env.docs / "a"), s)
    assert out.code == "denied_unknown"
    assert env.confirmer.questions == []


def test_r3_is_denied_in_lite_without_asking(tmp_path):
    env = Env(tmp_path, Answer.ONCE)
    out = env.gate.handle(request(env, "delete", env.docs / "a"), SessionState())
    assert out.code == "denied_level" and out.level == Level.R3
    assert env.confirmer.questions == []


def test_taint_from_a_read_raises_the_next_write(tmp_path):
    env = Env(tmp_path, Answer.ALWAYS)
    s = SessionState()
    assert env.gate.handle(request(env, "write", env.docs / "a"), s).allowed  # R2, clean
    assert env.gate.handle(request(env, "read", env.docs / "mail.eml"), s).allowed
    assert s.tainted
    # The same write is now R3: the permission no longer covers it. Lite asks
    # again, "once" only, so the answer "always" counts as a no.
    out = env.gate.handle(request(env, "write", env.docs / "a"), s)
    assert out.code == "denied_user" and out.level == Level.R3
    q = env.confirmer.questions[-1]
    assert q.choices == (Answer.ONCE,)


def test_a_tainted_write_shows_exactly_what_will_be_written(tmp_path):
    """Decision 2026-11-03: "find a note and change it" works in one conversation."""
    env = Env(tmp_path, Answer.ONCE)
    s = SessionState()
    assert env.gate.handle(request(env, "read", env.docs / "note.txt"), s).allowed
    out = env.gate.handle(request(env, "write", env.docs / "note.txt"), s)
    assert out.allowed and out.level == Level.R3
    q = env.confirmer.questions[-1]
    assert q.content == {"path": str(env.docs / "note.txt"), "text": "secret contents"}
    assert "untrusted content is in the conversation" in q.raises
    # Never a lasting permission: the next write asks again.
    before = len(env.confirmer.questions)
    assert env.gate.handle(request(env, "write", env.docs / "note.txt"), s).allowed
    assert len(env.confirmer.questions) == before + 1


def test_a_tainted_write_raised_for_more_than_taint_is_still_denied(tmp_path):
    env = Env(tmp_path, Answer.ONCE)
    s = SessionState()
    s.taint("org.vilna.mcp.files.read")
    out = env.gate.handle(request(env, "write", env.other / "x"), s)  # also out of bounds
    assert out.code == "denied_level"
    out = env.gate.handle(request(env, "delete", env.docs / "a"), s)  # R3 on its own
    assert out.code == "denied_level"


def test_out_of_bounds_read_never_gets_a_lasting_permission(tmp_path):
    env = Env(tmp_path, Answer.SESSION)
    s = SessionState()
    out = env.gate.handle(request(env, "read", env.other / "x"), s)
    assert out.allowed and out.level == Level.R2
    q = env.confirmer.questions[0]
    assert Answer.ALWAYS not in q.choices
    # Session permission was given with no roots, so it covers nothing outside.
    env.gate.handle(request(env, "read", env.other / "y"), s)
    assert len(env.confirmer.questions) == 2


def test_answer_outside_choices_is_deny(tmp_path):
    env = Env(tmp_path, Answer.ALWAYS)
    out = env.gate.handle(request(env, "read", env.other / "x"), SessionState())
    assert out.code == "denied_user"


def test_crashing_dialog_is_deny(tmp_path):
    def boom(q):
        raise RuntimeError("no display")

    env = Env(tmp_path, boom)
    out = env.gate.handle(request(env, "read", env.docs / "a"), SessionState())
    assert not out.allowed and out.code == "denied_error"  # nobody said no


def test_tool_error_is_reported(tmp_path):
    env = Env(tmp_path, Answer.ONCE)
    env.files.fail = True
    out = env.gate.handle(request(env, "write", env.docs / "a"), SessionState())
    assert out.code == "tool_error" and out.message == "disk full"
    assert out.to_json()["decision"] == "allowed" and "result" not in out.to_json()


def test_journal_records_every_step_without_contents(tmp_path):
    env = Env(tmp_path, Answer.ALWAYS)
    env.gate.handle(request(env, "read", env.docs / "a"), SessionState())
    kinds = [r["kind"] for r in records(env)]
    assert kinds == ["request", "grant", "decision", "result"]
    text = env.config.journal_path.read_text()
    assert "secret contents" not in text
    assert len({r["action_id"] for r in records(env)}) == 1
    assert verify(env.config.journal_path).ok


def test_no_journal_no_action(tmp_path):
    env = Env(tmp_path, Answer.ONCE)
    env.journal.append("start", {})
    env.config.journal_path.write_text("tampered\n")  # the running journal notices
    out = env.gate.handle(request(env, "write", env.docs / "a"), SessionState())
    assert out.code == "denied_journal"
    assert env.files.calls == []


def test_tool_annotations_raise_level(tmp_path):
    env = Env(tmp_path, Answer.ONCE)
    env.files._annotations = {"destructiveHint": True}
    out = env.gate.handle(request(env, "read", env.docs / "a"), SessionState())
    assert out.code == "denied_level"


WEATHER = "org.vilna.mcp.weather"
HINTS = {"readOnlyHint": True, "openWorldHint": True}


def test_weather_stays_r1_until_the_model_has_seen_something_of_the_persons():
    """Decision 22.12.2026: no question for Vilna's weather in a clean conversation."""
    clean = SessionState()
    assert weather_exception(WEATHER, HINTS, clean, builtin=True) == (
        {"readOnlyHint": True},
        False,
    )
    clean.taint(f"{WEATHER}.weather_now")
    clean.taint("org.vilna.mcp.news.news_headlines")
    assert weather_exception(WEATHER, HINTS, clean, builtin=True)[1] is False

    after_mail = SessionState()
    after_mail.taint("org.vilna.mcp.mail.read_message")
    after_tool = SessionState(private=True)
    agent = SessionState()
    agent.taint("agent:claude")
    for seen in (after_mail, after_tool, agent):
        assert weather_exception(WEATHER, HINTS, seen, builtin=True) == (HINTS, True)


def test_the_weather_exception_is_for_vilnas_weather_only():
    s = SessionState()
    assert weather_exception("org.vilna.mcp.news", HINTS, s, builtin=True) == (HINTS, False)
    assert weather_exception(WEATHER, HINTS, s, builtin=False) == (HINTS, False)
    for other in ({"openWorldHint": True}, {**HINTS, "destructiveHint": True}):
        assert weather_exception(WEATHER, other, s, builtin=True) == (other, False)


def test_the_weather_is_not_asked_until_a_read_and_then_every_time(tmp_path):
    env = Env(tmp_path, Answer.ALWAYS)
    env.gate.tools.register(WEATHER, FakeFiles(HINTS))
    s = SessionState()

    def weather():
        return env.gate.handle(
            parse_request(
                {
                    "tool": WEATHER,
                    "operation": "weather_now",
                    "reason": "the user asked",
                    "arguments": {"place": "Sagunto"},
                }
            ),
            s,
        )

    first, second = weather(), weather()
    assert first.allowed and second.allowed and first.level == Level.R0
    assert env.confirmer.questions == []
    assert env.gate.handle(request(env, "read", env.docs / "a.txt"), s).allowed
    # Now the place name could carry something out: Sandro-lite does not run it at all.
    assert not weather().allowed
    env.gate.config = dataclasses.replace(env.gate.config, max_level=Level.R4)
    env.confirmer = env.gate.confirmer = Scripted(Answer.ONCE)
    assert weather().allowed and weather().allowed
    assert len(env.confirmer.questions) == 2
    assert env.confirmer.questions[-1].choices == (Answer.ONCE,)
    assert env.confirmer.questions[-1].content == {"place": "Sagunto"}
