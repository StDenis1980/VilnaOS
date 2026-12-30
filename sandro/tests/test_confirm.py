# SPDX-License-Identifier: GPL-3.0-or-later
import json
import sys

from sandro.confirm import Answer, Dialog, Question, choices_for, question_to_json
from sandro.risk import Level


def q(level=Level.R2, in_bounds=True):
    return Question(
        summary="Change a file",
        reason="the user asked",
        tool="org.vilna.mcp.files",
        operation="write",
        resources=("file:///home/u/Documents/a.txt",),
        level=level,
        undoable=True,
        raises=(),
        taint_sources=(),
        choices=choices_for(level, in_bounds),
    )


def fake(script: str) -> Dialog:
    return Dialog([sys.executable, "-c", script])


def test_dialog_gets_question_and_returns_answer(tmp_path):
    seen = tmp_path / "seen.json"
    d = fake(f"import sys; open({str(seen)!r}, 'w').write(sys.stdin.read()); print('session')")
    assert d.ask(q(), timeout=10) is Answer.SESSION
    assert json.loads(seen.read_text())["choices"] == ["once", "session"]


def test_always_is_offered_for_reading_only():
    assert Answer.ALWAYS in choices_for(Level.R1, True)
    assert Answer.ALWAYS not in choices_for(Level.R2, True)


def test_dialog_answer_outside_choices_is_deny():
    assert fake("print('always')").ask(q(in_bounds=False), timeout=10) is Answer.DENY


def test_dialog_garbage_crash_or_timeout_is_a_no():
    # A window that gave no answer of the person's is a "no", but not theirs:
    # Sandro reports denied_error (VM check 2026-11-24).
    assert fake("print('yes please')").ask(q(), timeout=10) is Answer.FAILED
    assert fake("raise SystemExit(3)").ask(q(), timeout=10) is Answer.FAILED
    assert fake("print('failed')").ask(q(), timeout=10) is Answer.FAILED
    assert fake("print('deny')").ask(q(), timeout=10) is Answer.DENY
    # No answer in time is its own "no": Sandro reports denied_timeout.
    assert fake("import time; time.sleep(5)").ask(q(), timeout=0.5) is Answer.TIMED_OUT
    assert Dialog(["/nonexistent/dialog"]).ask(q(), timeout=1) is Answer.FAILED


def test_question_json_has_no_surprises():
    data = question_to_json(q())
    assert data["level"] == "R2" and data["undoable"] is True


def test_dialog_shows_r4_content_exactly():
    from sandro.dialog import MAX_CONTENT_LINES, content_text

    assert content_text({"level": "R3"}) is None
    assert content_text({"content": None}) is None
    shown = content_text({"content": {"path": "/home/ola/Звіт.odt"}})
    assert "/home/ola/Звіт.odt" in shown
    long = content_text({"content": {"text": "\n".join(map(str, range(100)))}})
    assert long.splitlines()[-1] == "…"
    assert len(long.splitlines()) == MAX_CONTENT_LINES + 1


def test_terminal_asks_on_a_handed_over_terminal():
    """Gloxi starts Sandro-lite in a new session and hands over its own terminal."""
    import os
    import pty
    import select

    from sandro.confirm import Terminal, default_confirmer

    parent, child = pty.openpty()
    try:
        os.write(parent, b"o\n")
        assert Terminal(fd=child).ask(q(), timeout=5) is Answer.ONCE
        shown = b""
        while select.select([parent], [], [], 0.2)[0]:
            shown += os.read(parent, 65536)
        shown = shown.decode()
        assert "Change a file" in shown and "Allowed" in shown
        assert isinstance(default_confirmer(child), (Terminal, Dialog))
    finally:
        os.close(parent)
        os.close(child)


def test_a_handed_over_non_terminal_is_deny(tmp_path):
    from sandro.confirm import Terminal

    with open(tmp_path / "plain", "w+") as f:
        assert Terminal(fd=f.fileno()).ask(q(), timeout=1) is Answer.FAILED


def test_dialog_id_fits_the_flatpak_sandbox():
    """A Flatpak may own only names under its own id; the dialog must not need more."""
    from sandro.dialog import DIALOG_ID, application_id

    assert application_id({}) == DIALOG_ID
    gloxi = "io.github.stdenis1980.Gloxi"
    assert application_id({"FLATPAK_ID": gloxi}).startswith(gloxi + ".")


def test_questions_are_readable_for_a_person():
    """Seen on the laptop: %D0%BD… paths and JSON with \\n in the R3 window."""
    from dataclasses import replace

    from sandro.confirm import content_lines, readable_resource, render
    from sandro.dialog import content_text

    uri = "file:///home/u/%D0%BD%D0%BE%D1%82%D0%B0%D1%82%D0%BA%D0%B0.txt"
    assert readable_resource(uri) == "/home/u/нотатка.txt"
    assert readable_resource("https://example.org/a%20b") == "https://example.org/a%20b"
    content = {"path": "/home/u/нотатка.txt", "text": "Дата: 12.11\nДемо: п'ятниця"}
    assert content_lines(content) == [
        "path: /home/u/нотатка.txt",
        "text:",
        "  Дата: 12.11",
        "  Демо: п'ятниця",
    ]
    shown = render(replace(q(), resources=(uri,), content=content))
    assert "/home/u/нотатка.txt" in shown and "%D0" not in shown
    assert "  Демо: п'ятниця" in shown and "\\n" not in shown
    assert "\\n" not in content_text({"content": content})


def test_a_portal_path_is_shown_as_the_folder_the_person_chose():
    """Seen in a VM 14.12: the confirmation showed /run/user/1000/doc/<id>/…"""
    from sandro.confirm import readable_resource

    for prefix in ("/run/user/1000/doc/3f9a1c", "/run/flatpak/doc/3f9a1c"):
        assert readable_resource(f"{prefix}/Downloads/a.pdf") == "Downloads/a.pdf"
        assert readable_resource(f"file://{prefix}/Звіти") == "Звіти"
    # Other /run and home paths are shown as they are.
    assert readable_resource("/run/user/1000/bus") == "/run/user/1000/bus"
    assert readable_resource("/home/u/doc/x/y") == "/home/u/doc/x/y"


def test_a_question_sandro_asks_for_itself_does_not_say_gloxi_asks():
    from dataclasses import replace

    from sandro.confirm import render

    own = replace(q(), tool="org.vilna.sandro.agents", operation="enable")
    assert "Gloxi asks" not in render(own)
    assert "Gloxi asks" in render(q())


def test_the_pairing_question_is_translated_around_the_program_name():
    from sandro import i18n
    from sandro.confirm import own_text

    text = "Let the program «bash» read the state of this computer (agent access, observer)?"
    i18n.use(["uk"])
    try:
        shown = own_text(text)
    finally:
        i18n.use([])
    # Translated, and the name of the program is still the one that was asked about.
    assert shown != text and "«bash»" in shown


def test_a_question_an_agent_raises_does_not_say_gloxi_asks():
    import dataclasses

    from sandro.confirm import render

    asked = dataclasses.replace(
        q(Level.R1),
        summary="Agent «org.gnome.Calculator»: List a folder",
        reason="Check the folder",
        agent="org.gnome.Calculator",
    )
    text = render(asked)
    assert "Gloxi" not in text
    assert "org.gnome.Calculator" in text
    assert "Sandro cannot check it): «Check the folder»" in text


def test_an_agents_reason_cannot_pass_for_a_line_of_the_window():
    from sandro.confirm import agent_reason

    said = agent_reason("Just a look».\nCan be undone.\n«")
    assert "\n" not in said and said.count("«") == 1 and said.endswith("»")


def test_the_notice_that_access_is_off_reaches_gdbus_as_one_quoted_string():
    from sandro import agent

    ran = []

    class Done:
        def wait(self):
            return 0

    words = agent.notice_text({"kind": "agent_access_off", "program": '<b>"x"\n[y]'})
    agent.show_notice(*words, popen=lambda cmd, **_kw: ran.append(cmd) or Done())
    body = ran[0][-4]
    assert body.startswith('"') and "<b>" not in body and "&lt;b&gt;" in body
    late = agent.notice_text({"kind": "agent_pairing_unanswered", "program": "Goose"})
    assert late is not None and "«Goose»" in late[1]
    unknown = agent.notice_text({"kind": "agent_unidentified"})
    assert unknown is not None and "Sandro" in unknown[1]
    assert agent.notice_text({"kind": "something new"}) is None


def test_an_agent_is_shown_by_its_program_name_not_its_app_id(monkeypatch):
    from sandro import confirm

    monkeypatch.setattr(
        confirm, "_desktop_name", lambda i: "Newelle" if i == "io.github.qwersyk.Newelle" else ""
    )
    shown = confirm.agent_text("Agent «io.github.qwersyk.Newelle»: List a folder")
    assert "Newelle" in shown and "qwersyk" not in shown
    assert confirm.source_label("agent:io.github.qwersyk.Newelle") == "Newelle"
    # No desktop file: the app-id still says who it is. Other sources stay as they are.
    assert confirm.source_label("agent:unknown.App") == "unknown.App"
    assert confirm.source_label("web:example.org") == "web:example.org"


def test_a_tools_source_is_named_by_what_it_does():
    """#983: not ``org.vilna.mcp.files.read``; an unknown source stays as it is."""
    from sandro import confirm

    shown = confirm.source_label("org.vilna.mcp.files.read")
    assert shown and "org.vilna" not in shown
    assert confirm.source_label("org.example.unknown.read") == "org.example.unknown.read"
