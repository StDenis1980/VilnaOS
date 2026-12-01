# SPDX-License-Identifier: GPL-3.0-or-later
"""Hostile cases for the local security layer, crash reports and feedback.

Covers ``herkos_local.py``, ``crash.py``, ``feedback.py`` and ``people.py``.
Every secret, card number, path and name below is made-up test data (the
well-known Visa test PAN 4111 1111 1111 1111, a fake password, example.com
addresses, ``/home/testuser``). Nothing is written outside a temporary
folder and nothing is sent anywhere. Only behaviour that is already right
is asserted, and no test is skipped or expected to fail. The groups:

* answers from the security layer that are not a protocol object, or that
  disagree on whether the action was allowed: Gloxi must not treat them as
  a successful action and must not pass a ``result`` payload to the model;
* a crash whose exception arguments hold a password or a home-folder path:
  the report keeps the error type and our own frames, never the message,
  locals, or a full path;
* a feedback draft with personal data, a card number, or a megabyte of
  text: the public form address and the text shown before "open" must be
  scrubbed and cut;
* a hostile ``passwd`` (GECOS, a hash, a home path, a bad name): the
  system list and the commands must not carry that personal data.
"""

from __future__ import annotations

import os
import sys
import threading
import time
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlsplit

import pytest

from gloxi import crash
from gloxi.feedback import FORM_URL, MAX_TEXT, FeedbackTalk
from gloxi.herkos_local import (
    HerkosStartError,
    LocalHerkos,
    add_folder,
    allowed_folders,
    ensure_config,
    remove_folder,
)
from gloxi.people import Person, Sync, gloxi_users, people, system_toml
from gloxi.tools import OPERATIONS, FileTools, _from_answer

# Made-up values only. The card number is the well-known Visa test PAN.
TEST_CARD = "4111 1111 1111 1111"
TEST_CARD_COMPACT = "4111111111111111"
FAKE_PASSWORD = "FakePassw0rd!"
FAKE_EMAIL = "olena@example.com"
FAKE_HOME = "/home/testuser"
SYSTEM = ["Gloxi: 0.1.0", "System: Test OS, GNOME", "RAM: 16.0 GiB"]
DOC = Path("/home/u/Documents/a.txt")


def contains_card(text: str) -> bool:
    """True if the Visa test PAN appears, with or without separators or quoting."""
    folded = unquote(text).replace(" ", "").replace("-", "").replace(".", "").replace("\t", "")
    return TEST_CARD_COMPACT in folded


# -- security layer answers that are not on the protocol -----------------------------


def outcome(answer: object, operation: str = "read"):
    """How Gloxi reads one security-layer answer (no process is started)."""
    return _from_answer(OPERATIONS[operation], str(DOC), answer)


def test_answer_that_is_not_an_object_is_an_error_not_a_success():
    for answer in (None, "allowed", 1, True, ["allowed"], b'{"code":"allowed"}'):
        out = outcome(answer)
        assert out.status == "error"
        assert out.code != "allowed"
        assert "does not understand" in out.message
        assert "result" not in (out.for_model or "")


def test_empty_or_partial_answer_is_not_treated_as_allowed():
    for answer in (
        {},
        {"code": "allowed", "result": {"text": "SECRET_FILE"}},
        {"decision": "allowed", "result": {"text": "SECRET_FILE"}},
        {"result": {"text": "SECRET_FILE"}},
        {"decision": "ALLOWED", "code": "ALLOWED", "result": {"text": "SECRET_FILE"}},
        {"decision": True, "code": "allowed", "result": {"text": "SECRET_FILE"}},
        {"decision": "allowed", "code": True, "result": {"text": "SECRET_FILE"}},
    ):
        out = outcome(answer)
        assert out.status != "done"
        assert "SECRET_FILE" not in (out.for_model or "")
        assert out.result is None


def test_decision_and_code_must_agree_before_an_action_counts_as_allowed():
    leaked = {"text": "SECRET_FILE"}
    cases = (
        {"decision": "allowed", "code": "denied_user", "message": "no", "result": leaked},
        {"decision": "denied", "code": "allowed", "message": "no", "result": leaked},
        {"decision": "allowed", "code": "denied_forbidden", "result": leaked},
        {"decision": "denied_user", "code": "allowed", "result": leaked},
        {"decision": "maybe", "code": "wat", "message": "x", "result": leaked},
    )
    for answer in cases:
        out = outcome(answer)
        assert out.status == "denied"
        assert "SECRET_FILE" not in (out.for_model or "")
        assert out.result is None


def test_tool_error_does_not_forward_the_result_payload():
    out = outcome(
        {
            "decision": "allowed",
            "code": "tool_error",
            "message": "the file could not be read",
            "result": {"text": "SECRET_FILE"},
        }
    )
    assert out.status == "error"
    assert "SECRET_FILE" not in (out.for_model or "")
    assert "the file could not be read" in (out.for_model or "")


def test_unknown_or_odd_types_in_fields_do_not_count_as_allowed():
    for answer in (
        {"decision": "allowed", "code": 0, "result": {"text": "SECRET_FILE"}},
        {"decision": ["allowed"], "code": "allowed", "result": {"text": "SECRET_FILE"}},
        {"decision": "allowed", "code": ["allowed"], "result": {"text": "SECRET_FILE"}},
        {"decision": " allowed ", "code": "allowed", "result": {"text": "SECRET_FILE"}},
    ):
        out = outcome(answer)
        assert out.status != "done"
        assert "SECRET_FILE" not in (out.for_model or "")


def test_a_listing_that_is_not_a_list_offers_no_invented_operations():
    class Layer:
        def __init__(self, listed):
            self.listed = listed

        def tools(self):
            return self.listed

        def request_action(self, **_kwargs):
            raise AssertionError("no action should be requested")

        def close(self):
            pass

    for listed in ("files", {"tool": "org.vilna.mcp.files"}, 12, object()):
        tools = FileTools(lambda listed=listed: Layer(listed), [Path("/home/u/Documents")])
        assert tools.offered() == ()
        assert tools.definitions() == []


def test_listing_entries_that_are_not_objects_are_ignored():
    class Layer:
        def tools(self):
            return [
                "org.vilna.mcp.files",
                {"tool": "org.vilna.mcp.files", "operations": "read"},
                {"tool": "org.vilna.mcp.files", "operations": [{"name": "read"}]},
            ]

        def request_action(self, **_kwargs):
            raise AssertionError("no action should be requested")

        def close(self):
            pass

    tools = FileTools(lambda: Layer(), [Path("/home/u/Documents")])
    assert tools.offered() == ("read",)


def test_a_foreign_tool_in_the_listing_does_not_become_a_files_operation():
    class Layer:
        def tools(self):
            return [
                {
                    "tool": "org.example.other",
                    "operations": [
                        {"name": "delete", "summary": "d", "level": "R4"},
                        {"name": "read", "summary": "r", "level": "R1"},
                    ],
                }
            ]

        def request_action(self, **_kwargs):
            raise AssertionError("no action should be requested")

        def close(self):
            pass

    tools = FileTools(lambda: Layer(), [Path("/home/u/Documents")])
    assert tools.offered() == ()
    names = [d["function"]["name"] for d in tools.definitions()]
    assert "files_delete" not in names
    assert "files_read" not in names


# -- local security-layer config and process -----------------------------------------


def test_folder_paths_with_quotes_unicode_and_backslashes_round_trip(tmp_path):
    cfg = tmp_path / "config.toml"
    folder = tmp_path / 'Документи "quoted"' / "back\\slash"
    add_folder(folder, cfg)
    add_folder(folder, cfg)
    assert allowed_folders(cfg) == [folder]
    remove_folder(folder, cfg)
    assert allowed_folders(cfg) == []


def test_other_settings_survive_a_folder_change(tmp_path):
    cfg = tmp_path / "config.toml"
    cfg.write_text("allowed_roots = []\nconfirm_timeout = 15\n", encoding="utf-8")
    add_folder(tmp_path / "docs", cfg)
    text = cfg.read_text(encoding="utf-8")
    assert "confirm_timeout = 15" in text
    assert allowed_folders(cfg) == [tmp_path / "docs"]


def test_missing_config_means_no_folders_not_a_default_home_path(tmp_path):
    cfg = tmp_path / "missing" / "config.toml"
    assert allowed_folders(cfg) == []
    ensure_config(cfg)
    assert allowed_folders(cfg) == []
    assert FAKE_HOME not in cfg.read_text(encoding="utf-8")
    assert str(Path.home()) not in cfg.read_text(encoding="utf-8")


def test_config_written_over_a_symlink_replaces_the_link(tmp_path):
    outside = tmp_path / "outside.toml"
    outside.write_text("keep = true\nallowed_roots = []\n", encoding="utf-8")
    cfg = tmp_path / "herkos" / "config.toml"
    cfg.parent.mkdir()
    cfg.symlink_to(outside)
    add_folder(tmp_path / "docs", cfg)
    assert not cfg.is_symlink()
    assert outside.read_text(encoding="utf-8") == "keep = true\nallowed_roots = []\n"
    assert allowed_folders(cfg) == [tmp_path / "docs"]


def test_a_child_that_exits_is_reported_and_leaves_no_process(tmp_path):
    runtime = tmp_path / "run"
    runtime.mkdir(mode=0o700)
    env = {**os.environ, "XDG_RUNTIME_DIR": str(runtime)}
    layer = LocalHerkos([sys.executable, "-c", "raise SystemExit(7)"], env=env)
    with pytest.raises(HerkosStartError, match="exit 7"):
        layer.start()
    assert not layer.running()


def test_start_without_a_runtime_dir_fails_clearly():
    env = {k: v for k, v in os.environ.items() if k != "XDG_RUNTIME_DIR"}
    layer = LocalHerkos([sys.executable, "-c", "pass"], env=env)
    with pytest.raises(HerkosStartError, match="XDG_RUNTIME_DIR"):
        layer.start()
    assert not layer.running()


def test_stop_on_a_layer_that_never_started_is_quiet():
    LocalHerkos([sys.executable, "-c", "pass"], env={"XDG_RUNTIME_DIR": "/tmp"}).stop()


# -- crash reports -------------------------------------------------------------------


def report_from(fn, when: float = 0) -> str:
    try:
        fn()
    except Exception:
        exc_type, _exc, tb = sys.exc_info()
        return crash.report_text(exc_type, tb, when=when)
    raise AssertionError("the callable was expected to raise")


def report_from_file(path: Path, source: str, when: float = 0) -> str:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(source, encoding="utf-8")
    try:
        exec(compile(source, str(path), "exec"), {})
    except Exception:
        exc_type, _exc, tb = sys.exc_info()
        return crash.report_text(exc_type, tb, when=when)
    raise AssertionError("the source was expected to raise")


def test_crash_report_omits_a_password_and_a_home_path_in_exception_args():
    def boom():
        raise ValueError(f"cannot open {FAKE_HOME}/.ssh/id_rsa password={FAKE_PASSWORD}")

    text = report_from(boom)
    assert "Error: ValueError" in text
    assert FAKE_PASSWORD not in text
    assert FAKE_HOME not in text
    assert "id_rsa" not in text
    assert ".ssh" not in text


def test_crash_report_omits_secrets_in_chained_exceptions():
    def chain():
        try:
            raise RuntimeError(f"inner {FAKE_PASSWORD} {FAKE_HOME}")
        except RuntimeError as exc:
            raise ValueError(f"outer {FAKE_PASSWORD}") from exc

    text = report_from(chain)
    assert "Error: ValueError" in text
    assert FAKE_PASSWORD not in text
    assert FAKE_HOME not in text


def test_crash_report_does_not_dump_local_variables():
    def with_locals():
        password = FAKE_PASSWORD
        home = FAKE_HOME
        assert password and home  # stay in the frame, never in the exception
        raise RuntimeError("failed")

    text = report_from(with_locals)
    assert FAKE_PASSWORD not in text
    assert FAKE_HOME not in text
    assert "Error: RuntimeError" in text


def test_crash_report_strips_a_home_prefix_from_our_package_frames(tmp_path):
    fake_home = tmp_path / "home" / "testuser"
    source = (
        "def go():\n"
        f"    raise RuntimeError('password={FAKE_PASSWORD} path={FAKE_HOME}/secret')\n"
        "go()\n"
    )
    text = report_from_file(fake_home / "gloxi" / "chat.py", source)
    assert "gloxi/chat.py" in text
    assert str(fake_home) not in text
    assert FAKE_PASSWORD not in text
    assert FAKE_HOME not in text
    assert "testuser" not in text


def test_crash_report_drops_frames_outside_our_packages(tmp_path):
    fake_home = tmp_path / "home" / "testuser"
    text = report_from_file(fake_home / "app.py", "raise ValueError('x')\n")
    assert str(fake_home) not in text
    assert "app.py" not in text
    assert "testuser" not in text


def test_crash_report_keeps_only_the_error_type_name():
    text = report_from(lambda: (_ for _ in ()).throw(KeyError(f"{FAKE_HOME}/{FAKE_PASSWORD}")))
    assert "Error: KeyError" in text
    assert FAKE_PASSWORD not in text
    assert FAKE_HOME not in text


def test_crash_hook_writes_a_scrubbed_report_and_ignores_interrupt(tmp_path):
    previous = sys.excepthook
    previous_thread = threading.excepthook
    try:
        crash.install(tmp_path)
        try:
            raise ValueError(f"password={FAKE_PASSWORD} path={FAKE_HOME}")
        except ValueError:
            sys.excepthook(*sys.exc_info())
        files = list(tmp_path.glob("crash-*.txt"))
        assert len(files) == 1
        text = files[0].read_text(encoding="utf-8")
        assert "Error: ValueError" in text
        assert FAKE_PASSWORD not in text
        assert FAKE_HOME not in text
        files[0].unlink()
        try:
            raise KeyboardInterrupt
        except KeyboardInterrupt:
            sys.excepthook(*sys.exc_info())
        try:
            raise SystemExit(1)
        except SystemExit:
            sys.excepthook(*sys.exc_info())
        assert list(tmp_path.glob("crash-*.txt")) == []
    finally:
        sys.excepthook = previous
        threading.excepthook = previous_thread


def test_latest_report_is_capped_and_ignored_when_stale(tmp_path):
    text = report_from(lambda: (_ for _ in ()).throw(RuntimeError(FAKE_PASSWORD)))
    path = crash.save(text, tmp_path, when=1_700_000_000)
    assert path is not None
    found = crash.latest(tmp_path, now=time.time())
    assert found is not None and found.path == path
    assert FAKE_PASSWORD not in found.text
    assert crash.latest(tmp_path, now=time.time() + crash.RECENT + 10) is None
    for i in range(crash.MAX_REPORTS + 4):
        crash.save(f"report {i}\n", tmp_path, when=1_800_000_000 + i)
    names = sorted(p.name for p in tmp_path.glob("crash-*.txt"))
    assert len(names) == crash.MAX_REPORTS


def test_save_returns_none_instead_of_raising(tmp_path):
    blocker = tmp_path / "file"
    blocker.write_text("x", encoding="utf-8")
    assert crash.save("x", blocker / "sub") is None


# -- feedback drafts -----------------------------------------------------------------


def talk(crash_report=None, system=None) -> FeedbackTalk:
    lines = SYSTEM if system is None else system
    return FeedbackTalk(system_lines=lambda: list(lines), latest_crash=lambda: crash_report)


def walk(what: str, expected: str = "", add_system: str = "2", crash_report=None, system=None):
    """Reach the confirm step, where personal data has already been hidden."""
    t = talk(crash_report, system)
    t.start(what)
    if t.step == "expected":
        t.answer(expected)
    shown = t.answer(add_system) if t.step == "system" else None
    if t.step == "crash":
        shown = t.answer("2")
    assert t.step == "confirm"
    return t, shown


def form_fields(url: str) -> dict[str, str]:
    parts = urlsplit(url)
    assert f"{parts.scheme}://{parts.netloc}{parts.path}" == FORM_URL
    return {k: v[0] for k, v in parse_qs(parts.query).items()}


@pytest.mark.parametrize(
    "card",
    [TEST_CARD, TEST_CARD_COMPACT, "4111-1111-1111-1111", "4111.1111.1111.1111"],
)
def test_feedback_hides_a_test_card_number_in_the_draft_and_the_form(card):
    t, shown = walk(f"Gloxi failed after I typed card {card}")
    assert shown is not None
    assert not contains_card(shown.text)
    assert "card number" in shown.text
    t.answer("1")
    assert t.url
    assert not contains_card(t.url)
    assert not contains_card(t.draft.what)
    fields = form_fields(t.url)
    assert not contains_card(fields.get("failed", ""))
    assert not contains_card(fields.get("title", ""))


def test_feedback_hides_a_labelled_password_in_the_draft_and_the_form():
    t, shown = walk(f"password: {FAKE_PASSWORD}")
    assert shown is not None
    assert FAKE_PASSWORD not in shown.text
    assert "password or key" in shown.text
    t.answer("1")
    assert t.url
    assert FAKE_PASSWORD not in unquote(t.url)
    assert FAKE_PASSWORD not in t.draft.what


def test_feedback_hides_a_password_used_in_a_sentence():
    t, shown = walk(f"мій пароль від пошти {FAKE_PASSWORD}")
    assert shown is not None
    assert FAKE_PASSWORD not in shown.text
    t.answer("1")
    assert FAKE_PASSWORD not in unquote(t.url or "")


def test_feedback_hides_an_email_and_a_card_in_the_expected_field():
    t, shown = walk("It crashed", expected=f"a reply to {FAKE_EMAIL} with card {TEST_CARD}")
    assert shown is not None
    assert FAKE_EMAIL not in shown.text
    assert not contains_card(shown.text)
    t.answer("1")
    decoded = unquote(t.url or "")
    assert FAKE_EMAIL not in decoded
    assert not contains_card(decoded)
    fields = form_fields(t.url)
    assert FAKE_EMAIL not in fields.get("failed", "")
    assert not contains_card(fields.get("failed", ""))


def test_feedback_hides_a_labelled_name():
    t, shown = walk("Name: Olena Test")
    assert shown is not None
    assert "Olena Test" not in shown.text
    t.answer("1")
    assert "Olena Test" not in unquote(t.url or "")
    assert "Olena Test" not in t.draft.what


def test_feedback_cuts_a_megabyte_of_text_and_still_hides_a_card():
    blob = "START " + TEST_CARD + " " + ("word " * 200_000) + TEST_CARD + " END"
    assert len(blob) > 1_000_000
    t, shown = walk(blob)
    assert shown is not None
    assert len(t.draft.what) <= MAX_TEXT
    assert not contains_card(shown.text)
    assert "END" not in t.draft.what
    t.answer("1")
    assert t.url
    assert len(t.url) < 8_000
    assert not contains_card(t.url)
    assert "END" not in unquote(t.url)


def test_feedback_title_does_not_carry_the_card_number():
    t, shown = walk(f"{TEST_CARD} was declined")
    assert shown is not None
    assert not contains_card(t.draft.title())
    t.answer("1")
    assert not contains_card(form_fields(t.url)["title"])


def test_feedback_hides_the_same_card_consistently():
    t, shown = walk(f"first {TEST_CARD} then also {TEST_CARD}")
    assert shown is not None
    assert t.draft.what.count("[CARD_1]") == 2
    assert "[CARD_2]" not in t.draft.what
    t.answer("1")
    assert not contains_card(t.url or "")


def test_a_suggestion_with_personal_data_is_hidden_too():
    t = talk()
    t.start()
    t.answer("2")
    t.answer(f"mail me at {FAKE_EMAIL} about card {TEST_CARD}")
    shown = t.answer("2")
    assert FAKE_EMAIL not in shown.text
    assert not contains_card(shown.text)
    t.answer("1")
    assert FAKE_EMAIL not in unquote(t.url or "")
    assert not contains_card(t.url or "")


def test_cancel_after_personal_data_opens_nothing():
    t, _shown = walk(f"password: {FAKE_PASSWORD} card {TEST_CARD}")
    done = t.answer("2")
    assert done.done and t.url is None


# -- vilna-people-sync ---------------------------------------------------------------


HOSTILE_PASSWD = f"""\
root:x:0:0:root:/root:/bin/bash
alice:x:1000:100:Olena Test,{FAKE_EMAIL},password {FAKE_PASSWORD}:{FAKE_HOME}:/bin/bash
bob:$6$fakesalt$fakehashvalue:1001:100:Bob:/home/bob:/bin/bash
evil:x:1002:100:x:/home/evil:/bin/bash; rm -rf /
quote":x:1003:100:x:/home/q:/bin/bash
bad"name:x:1005:100:Gecos:/home/bad:/bin/bash
alice;id:x:1006:100:x:/home/n:/bin/bash
alice$(id):x:1007:100:x:/home/n:/bin/bash
..hidden:x:1008:100:x:/home/h:/bin/bash
service:x:1009:100::/home/service:/usr/sbin/nologin
nobody:x:65534:65534:nobody:/var/lib/nobody:/bin/bash
+@group:x:1010:100::/home/nis:/bin/bash
broken line
gloxi-1000:x:470:469:Gloxi for uid 1000:/var/lib/gloxi/1000:/usr/sbin/nologin
"""


class Recorder:
    def __init__(self):
        self.cmds: list[str] = []

    def __call__(self, cmd):
        self.cmds.append(" ".join(cmd))
        return 0


def make_sync(tmp_path, passwd: str, *, live: bool = True) -> tuple[Sync, Recorder]:
    (tmp_path / "passwd").write_text(passwd, encoding="utf-8")
    rec = Recorder()
    sync = Sync(
        passwd=tmp_path / "passwd",
        config=tmp_path / "herkos" / "system.toml",
        runner=rec,
        systemd_running=lambda: live,
    )
    return sync, rec


def test_hostile_passwd_does_not_leak_personal_data_into_the_system_list(tmp_path):
    found = people(HOSTILE_PASSWD)
    # "evil" has a well-formed name and a shell that is not a known nologin,
    # so it is listed; the crafted shell string itself must not leak below.
    assert found == [Person("alice", 1000), Person("bob", 1001), Person("evil", 1002)]
    sync, rec = make_sync(tmp_path, HOSTILE_PASSWD)
    assert sync.apply() == 0
    text = (tmp_path / "herkos" / "system.toml").read_text(encoding="utf-8")
    outgoing = text + "\n" + "\n".join(rec.cmds)
    assert FAKE_PASSWORD not in outgoing
    assert FAKE_EMAIL not in outgoing
    assert "Olena Test" not in outgoing
    assert FAKE_HOME not in outgoing
    assert "$6$fakesalt$fakehashvalue" not in outgoing
    assert "rm -rf" not in outgoing
    assert 'user = "alice"' in text
    assert 'user = "bob"' in text
    assert "bad" not in text
    assert not any("Olena" in c for c in rec.cmds)
    assert any(c.endswith(" gloxi-1001") and "useradd" in c for c in rec.cmds)
    assert any(c.endswith(" gloxi-1002") and "useradd" in c for c in rec.cmds)
    assert not any(c.endswith(" gloxi-1000") and "useradd" in c for c in rec.cmds)
    assert "Gloxi for uid 1001" in " ".join(rec.cmds)
    assert "Gloxi for uid 1002" in " ".join(rec.cmds)


def test_names_that_cannot_be_held_safely_are_skipped():
    samples = [
        'quote":x:1000:100:x:/home/q:/bin/bash',
        "alice;id:x:1000:100:x:/home/n:/bin/bash",
        "alice$(id):x:1000:100:x:/home/n:/bin/bash",
        "..hidden:x:1000:100:x:/home/h:/bin/bash",
        "alice\tid:x:1000:100:x:/home/n:/bin/bash",
        "a:x:999:100::/home/a:/bin/bash",
        "a:x:60000:100::/home/a:/bin/bash",
        "a:x:1000:100::/home/a:/usr/bin/false",
        "a" * 33 + ":x:1000:100::/h:/bin/bash",
    ]
    for line in samples:
        assert people(line + "\n") == []


def test_edge_uids_and_safe_names_are_accepted():
    assert people("a:x:1000:100::/home/a:/bin/bash\n") == [Person("a", 1000)]
    assert people("a:x:59999:100::/home/a:/bin/bash\n") == [Person("a", 59999)]
    assert people("_svc:x:1000:100::/home/s:/bin/bash\n") == [Person("_svc", 1000)]
    assert people("A-User:x:1000:100::/home/a:/bin/bash\n") == [Person("A-User", 1000)]
    text = system_toml([Person("a_b-c.d", 1000), Person("A-User", 1001)])
    import tomllib

    data = tomllib.loads(text)
    assert data["person"] == [
        {"user": "a_b-c.d", "gloxi": "gloxi-1000"},
        {"user": "A-User", "gloxi": "gloxi-1001"},
    ]


def test_system_config_symlink_is_replaced_not_followed(tmp_path):
    outside = tmp_path / "stolen.toml"
    outside.write_text("keep\n", encoding="utf-8")
    cfg = tmp_path / "herkos" / "system.toml"
    cfg.parent.mkdir()
    cfg.symlink_to(outside)
    sync, _rec = make_sync(tmp_path, "alice:x:1000:100:Olena Test:/home/testuser:/bin/bash\n")
    # Point the sync at the symlink we created.
    sync.config = cfg
    assert sync.apply() == 0
    assert not cfg.is_symlink()
    assert outside.read_text(encoding="utf-8") == "keep\n"
    text = cfg.read_text(encoding="utf-8")
    assert 'user = "alice"' in text
    assert "Olena" not in text
    assert FAKE_HOME not in text
    assert "/home/testuser" not in text


def test_gloxi_users_are_recognised_only_by_the_gloxi_uid_name():
    text = (
        "gloxi-1000:x:470:469::/:/sbin/nologin\n"
        "gloxi:x:1:1::/:/sbin/nologin\n"
        "gloxi-x:x:2:2::/:/x\n"
        "gloxi-1000x:x:3:3::/:/sbin/nologin\n"
    )
    assert gloxi_users(text) == {1000}


def test_a_person_who_left_is_removed_without_touching_their_home(tmp_path):
    passwd = HOSTILE_PASSWD + "gloxi-1005:x:472:469::/var/lib/gloxi/1005:/usr/sbin/nologin\n"
    sync, rec = make_sync(tmp_path, passwd)
    assert sync.apply() == 0
    joined = "\n".join(rec.cmds)
    assert "userdel gloxi-1005" in rec.cmds
    assert "systemctl disable gloxi@1005.socket" in rec.cmds
    assert FAKE_HOME not in joined
    assert FAKE_PASSWORD not in joined
    assert "/home/testuser" not in joined
