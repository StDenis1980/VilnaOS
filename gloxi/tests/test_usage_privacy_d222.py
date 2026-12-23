# SPDX-License-Identifier: GPL-3.0-or-later
"""Privacy and hostile-input tests for gloxi.usage_log and gloxi.usage_share (D222).

Verifies that:
- names, emails, phone numbers, filesystem paths, IBANs, and tokens never enter
  the local usage log or outgoing usage reports;
- nothing is transmitted without explicit consent (off by default, damaged or
  ambiguous state fails closed);
- revoking consent (via /stats "No" or forget()) stops sending and erases
  the pending queue;
- filesystem operations harden against symlinks, FIFOs, and lax permissions.

Genuine defects present on origin/main are marked xfail(strict=True)
rather than weakened.
"""

from __future__ import annotations

import json
import os
import socket
import stat
import threading
from pathlib import Path
from typing import Any

import httpx
import pytest
from fake_server import FakeLlamaServer
from gloxi.usage_log import KEEP, MAX_BYTES, UsageLog, default_path, summary
from gloxi.usage_share import CHUNKS, MAX_CHARS, UsageShare
from helpers import ask, make_conversation

from gloxi import usage_share

# ---------------------------------------------------------------------------
# Synthetic PII & secret builders (assembled from pieces; all fictional)
# ---------------------------------------------------------------------------


def _fake_email() -> str:
    return "".join(["olena", ".", "kovalenko", "@", "mail", ".", "example", ".", "org"])


def _fake_phone() -> str:
    return "".join(["+", "34", " ", "612", " ", "555", " ", "019"])


def _fake_phone_compact() -> str:
    return "".join(["+", "34", "-", "612", "-", "555", "-", "019"])


def _fake_iban() -> str:
    return "".join(["ES", "91", " ", "2100", " ", "0418", " ", "4502", " ", "0005", " ", "1332"])


def _fake_iban_compact() -> str:
    return _fake_iban().replace(" ", "")


def _fake_unix_path() -> str:
    return "".join(["/", "ho", "me", "/", "olena", "/", "Documents", "/", "tax-2026.pdf"])


def _fake_win_path() -> str:
    return "".join(["C:", "\\", "Us", "ers", "\\", "Olena", "\\", "Desktop", "\\", "keys.txt"])


def _fake_name() -> str:
    return "Olena Kovalenko"


def _fake_token() -> str:
    return "".join(["ghp", "_", "A1b2C3d4E5f6G7h8I9j0K1l2M3n4O5p6Q7r8"])


def _all_pii_needles() -> list[str]:
    return [
        "Olena",
        "Kovalenko",
        "olena",
        "kovalenko",
        _fake_email(),
        _fake_phone(),
        "612 555 019",
        "612-555-019",
        _fake_iban(),
        _fake_iban_compact(),
        "21000418450200051332",
        _fake_unix_path(),
        "tax-2026.pdf",
        _fake_win_path(),
        "keys.txt",
        _fake_token(),
    ]


def _pii_blob() -> str:
    return (
        f"Hi {_fake_name()}, email {_fake_email()}, call {_fake_phone()}, "
        f"IBAN {_fake_iban()}, files {_fake_unix_path()} and {_fake_win_path()}, "
        f"ref {_fake_token()}."
    )


class _Clock:
    def __init__(self, start: float = 1_800_000_000.0) -> None:
        self.now = start

    def __call__(self) -> float:
        return self.now


def _make_pair(
    tmp_path: Path,
    *,
    taken: bool = True,
    delete_result: str | None = None,
    test_build: bool = True,
) -> tuple[UsageLog, UsageShare, _Clock, list[str], list[list[str]]]:
    clock = _Clock()
    log = UsageLog(tmp_path / "usage.jsonl", clock=clock)
    posted: list[str] = []
    deleted: list[list[str]] = []

    def post(text: str) -> tuple[str | None, str | None]:
        posted.append(text)
        return (f"id-{len(posted)}", None) if taken else (None, "HTTP 500")

    def delete(ids: list[str]) -> str | None:
        deleted.append(list(ids))
        return delete_result

    share = UsageShare(log, post=post, delete=delete, clock=clock, test_build=test_build)
    return log, share, clock, posted, deleted


def _record_message(log: UsageLog, clock: _Clock, step: float = 1.0) -> None:
    clock.now += step
    turn = log.turn()
    turn.lang = "uk"
    turn.said("ok")
    log.write(turn, None)


# ===========================================================================
# 1. End-to-end & unit privacy: no PII/secrets in collected or sent data
# ===========================================================================


def test_e2e_conversation_strips_all_pii_from_log_summary_and_sent_report(
    tmp_path: Path,
) -> None:
    blob = _pii_blob()
    clock = _Clock()
    log = UsageLog(tmp_path / "usage.jsonl", clock=clock)
    posted: list[str] = []
    share = UsageShare(
        log,
        post=lambda text: (posted.append(text) or f"id-{len(posted)}", None),
        delete=lambda _ids: None,
        clock=clock,
        test_build=True,
    )
    share.answer("1")
    clock.now += 5

    conv = make_conversation(FakeLlamaServer(f"Answer quoting {blob}"))
    conv.usage_log = log
    ask(conv, f"Prompt with {blob}")

    assert share.send() is None
    assert len(posted) == 1

    raw_log = log.path.read_text(encoding="utf-8")
    rendered_summary = summary(log.read())
    sent_text = posted[0]

    for surface in (raw_log, rendered_summary, sent_text):
        for needle in _all_pii_needles():
            assert needle not in surface, f"Leaked {needle!r} into output"


def test_follow_exception_message_with_pii_records_only_class_name(tmp_path: Path) -> None:
    log = UsageLog(tmp_path / "usage.jsonl")
    turn = log.turn()

    def failing() -> Any:
        yield ""
        raise RuntimeError(f"Failed for {_pii_blob()}")

    with pytest.raises(RuntimeError):
        list(log.follow(turn, failing()))

    (rec,) = log.read()
    assert rec["error"] == "RuntimeError"
    raw = log.path.read_text(encoding="utf-8")
    for needle in _all_pii_needles():
        assert needle not in raw


def test_follow_keyboard_interrupt_and_generator_exit_record_stopped(tmp_path: Path) -> None:
    log = UsageLog(tmp_path / "usage.jsonl")

    def interrupted() -> Any:
        yield f"partial {_pii_blob()}"
        raise KeyboardInterrupt(_pii_blob())

    with pytest.raises(KeyboardInterrupt):
        list(log.follow(log.turn(), interrupted()))

    def infinite() -> Any:
        yield f"first {_pii_blob()}"
        yield "second"

    gen = log.follow(log.turn(), infinite())
    next(gen)
    gen.close()

    records = log.read()
    assert [r["error"] for r in records] == ["stopped", "stopped"]
    raw = log.path.read_text(encoding="utf-8")
    for needle in _all_pii_needles():
        assert needle not in raw


def test_https_post_payload_is_strictly_allowlisted_and_uses_random_uuid(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    monkeypatch.setattr(usage_share, "reportd_socket", lambda: str(tmp_path / "no-such.sock"))
    captured: list[tuple[str, dict[str, Any]]] = []

    class _Resp:
        status_code = 201

    def fake_post(url: str, *, json: dict[str, Any], timeout: float) -> _Resp:
        assert timeout > 0
        captured.append((url, dict(json)))
        return _Resp()

    monkeypatch.setattr(httpx, "post", fake_post)

    id1, err1 = usage_share.post("Gloxi usage\n2026-12-23T08:00 way=model")
    id2, err2 = usage_share.post("Gloxi usage\n2026-12-23T08:01 way=model")

    assert err1 is None and err2 is None
    assert id1 is not None and id2 is not None and id1 != id2
    assert len(captured) == 2

    allowed_keys = {"schema", "id", "kind", "channel", "program", "version", "text"}
    for url, body in captured:
        assert url == f"{usage_share.SERVER}/v1/feedback"
        assert set(body.keys()) == allowed_keys
        assert body["kind"] == "usage"
        assert body["channel"] == "gloxi"
        assert body["program"] == "gloxi"
        assert "contact" not in body
        assert "user" not in body
        assert "hostname" not in body


def test_reportd_post_payload_is_strictly_allowlisted(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    sock_path = tmp_path / "reportd.sock"
    received: list[dict[str, Any]] = []

    server = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    server.bind(str(sock_path))
    server.listen(1)

    def serve_once() -> None:
        conn, _ = server.accept()
        with conn:
            line = conn.makefile("rb").readline(65536)
            received.append(json.loads(line.decode("utf-8")))
            conn.sendall(b'{"id": "srv-1"}\n')

    thread = threading.Thread(target=serve_once, daemon=True)
    thread.start()
    monkeypatch.setattr(usage_share, "reportd_socket", lambda: str(sock_path))
    try:
        ident, err = usage_share.post("Gloxi usage\n2026-12-23T08:00 way=model")
    finally:
        thread.join(timeout=5)
        server.close()

    assert ident == "srv-1" and err is None
    assert len(received) == 1
    req = received[0]
    assert set(req.keys()) == {"op", "feedback"}
    assert req["op"] == "feedback"
    assert set(req["feedback"].keys()) == {"kind", "channel", "program", "version", "text"}
    assert req["feedback"]["kind"] == "usage"


def test_delete_batches_ids_in_chunks_of_100_without_extra_fields(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    monkeypatch.setattr(usage_share, "reportd_socket", lambda: str(tmp_path / "no-such.sock"))
    batches: list[dict[str, Any]] = []

    class _Resp:
        status_code = 200

    def fake_post(url: str, *, json: dict[str, Any], timeout: float) -> _Resp:
        assert url == f"{usage_share.SERVER}/v1/forget"
        batches.append(dict(json))
        return _Resp()

    monkeypatch.setattr(httpx, "post", fake_post)
    ids = [f"id-{i}" for i in range(205)]
    assert usage_share.delete(ids) is None
    assert [len(b["ids"]) for b in batches] == [100, 100, 5]
    assert all(set(b.keys()) == {"ids"} for b in batches)


# ===========================================================================
# 2. Consent & off-by-default enforcement
# ===========================================================================


def test_off_by_default_no_state_file_sends_nothing(tmp_path: Path) -> None:
    log, share, clock, posted, _deleted = _make_pair(tmp_path)
    _record_message(log, clock)
    assert share.consent() is None
    assert share.pending() == []
    assert share.due() is False
    assert share.send() is None
    share.send_if_due()
    assert posted == []


def test_cancel_leaves_consent_unset_and_sends_nothing(tmp_path: Path) -> None:
    log, share, clock, posted, _deleted = _make_pair(tmp_path)
    share.start()
    turn = share.cancel()
    assert turn.done is True
    assert share.consent() is None
    assert share.offer() is True
    _record_message(log, clock)
    assert share.due() is False
    assert share.send() is None
    assert posted == []


@pytest.mark.parametrize("raw_answer", ["", " ", "yes", "true", "y", "1 2", "0", "3", "ok"])
def test_ambiguous_answers_do_not_grant_consent(tmp_path: Path, raw_answer: str) -> None:
    log, share, clock, posted, _deleted = _make_pair(tmp_path)
    share.start()
    turn = share.answer(raw_answer)
    assert turn.done is False
    assert share.consent() is None
    _record_message(log, clock)
    assert share.send() is None
    assert posted == []


@pytest.mark.parametrize(
    "payload",
    [
        b'{"send": "true", "after": 0}',
        b'{"send": 1, "after": 0}',
        b'{"send": [true], "after": 0}',
        b'{"send": null, "after": 0}',
        b'{"after": 0}',
        b"{truncated",
        b"[]",
        b"\xff\xfe\x00\x01",
    ],
)
def test_corrupt_or_type_confused_state_fails_closed(tmp_path: Path, payload: bytes) -> None:
    log, share, clock, posted, _deleted = _make_pair(tmp_path)
    _record_message(log, clock)
    share.path.write_bytes(payload)
    assert share.consent() is None
    assert share.due() is False
    assert share.send() is None
    assert posted == []


def test_record_at_exact_consent_timestamp_is_not_sent(tmp_path: Path) -> None:
    log, share, clock, posted, _deleted = _make_pair(tmp_path)
    share.answer("1")
    # Write a record at exact same timestamp as consent (t == after)
    turn = log.turn()
    turn.said("ok")
    log.write(turn, None)
    assert share.pending() == []
    assert share.send() is None
    assert posted == []


def test_reconsent_after_revocation_never_sends_old_or_revoked_records(tmp_path: Path) -> None:
    log, share, clock, posted, _deleted = _make_pair(tmp_path)
    share.answer("1")
    _record_message(log, clock, step=10)  # t = +10 (unsent before revoke)
    clock.now += 10
    share.answer("2")  # revoke at +20
    _record_message(log, clock, step=10)  # t = +30 (during revoked period)
    clock.now += 10
    share.answer("1")  # re-consent at +40
    assert share.pending() == []
    _record_message(log, clock, step=10)  # t = +50 (after re-consent)
    assert len(share.pending()) == 1
    assert share.send() is None
    assert len(posted) == 1
    # Header + exactly 1 line (the t=+50 record)
    assert len(posted[0].splitlines()) == 2


def test_chunks_cap_limits_daily_uploads_per_send_call(tmp_path: Path) -> None:
    log, share, clock, posted, _deleted = _make_pair(tmp_path)
    share.answer("1")
    for _ in range(450):
        _record_message(log, clock)
    assert share.send() is None
    assert len(posted) == CHUNKS
    assert all(len(chunk) <= MAX_CHARS for chunk in posted)
    assert len(share.pending()) > 0


def test_send_respects_reentrancy_lock(tmp_path: Path) -> None:
    log, share, clock, posted, _deleted = _make_pair(tmp_path)
    share.answer("1")
    _record_message(log, clock)
    assert share._sending.acquire(blocking=False)
    try:
        assert share.send() is None
        assert posted == []
    finally:
        share._sending.release()


# ===========================================================================
# 3. Log lifecycle, rotation, default_path, and corrupt log tolerance
# ===========================================================================


def test_clear_deletes_log_and_summary_is_empty(tmp_path: Path) -> None:
    log = UsageLog(tmp_path / "usage.jsonl")
    turn = log.turn()
    turn.said("ok")
    log.write(turn, None)
    assert log.path.exists()
    log.clear()
    assert not log.path.exists()
    assert log.read() == []
    assert summary(log.read()) == "Nothing recorded yet."


def test_trim_caps_log_to_keep_records_when_over_max_bytes(tmp_path: Path) -> None:
    log = UsageLog(tmp_path / "usage.jsonl")
    # Pre-populate with KEEP + 50 records exceeding MAX_BYTES
    pad = "a" * 500
    with log.path.open("w", encoding="utf-8") as fh:
        for i in range(KEEP + 50):
            fh.write(json.dumps({"t": i, "path": "model", "calls": [pad]}) + "\n")
    assert log.path.stat().st_size > MAX_BYTES

    turn = log.turn()
    turn.said("ok")
    assert log.write(turn, None) is True

    records = log.read()
    assert len(records) == KEEP


def test_read_ignores_corrupt_non_dict_and_invalid_utf8_lines(tmp_path: Path) -> None:
    log = UsageLog(tmp_path / "usage.jsonl")
    log.path.write_text(
        '{"t": 1, "path": "model"}\n'
        "not json\n"
        "[1, 2, 3]\n"
        '"just a string"\n'
        '{"t": 2, "path": "recipe"}\n',
        encoding="utf-8",
    )
    records = log.read()
    assert [r["t"] for r in records] == [1, 2]

    log.path.write_bytes(b"\xff\xfe\x00\x00")
    assert log.read() == []


def test_default_path_env_precedence_and_relative_xdg_ignored() -> None:
    assert default_path({"GLOXI_STATE_DIRECTORY": "/var/lib/gloxi"}) == Path(
        "/var/lib/gloxi/usage.jsonl"
    )
    assert default_path({"STATE_DIRECTORY": "/run/gloxi"}) == Path("/run/gloxi/usage.jsonl")
    assert default_path({"XDG_STATE_HOME": "/tmp/xdg-state"}) == Path(
        "/tmp/xdg-state/gloxi/usage.jsonl"
    )
    # Relative XDG_STATE_HOME must be ignored per XDG Base Directory Specification
    rel = default_path({"XDG_STATE_HOME": "relative/path"})
    assert rel.is_absolute()
    assert rel == Path.home() / ".local" / "state" / "gloxi" / "usage.jsonl"


# ===========================================================================
# 4. Genuine bugs on origin/main (marked xfail(strict=True))
# ===========================================================================


@pytest.mark.xfail(
    strict=True,
    reason="Bug 1: answer('2') leaves 'after' in usage-share.json and pending() ignores consent()",
)
def test_revoke_via_answer_no_clears_pending_queue(tmp_path: Path) -> None:
    log, share, clock, posted, _deleted = _make_pair(tmp_path)
    share.answer("1")
    _record_message(log, clock)
    _record_message(log, clock)
    assert len(share.pending()) == 2

    share.answer("2")
    assert share.consent() is False
    assert share.pending() == []
    state = json.loads(share.path.read_text(encoding="utf-8"))
    assert state.get("after") is None
    assert share.send() is None
    assert posted == []


@pytest.mark.xfail(
    strict=True,
    reason="Bug 1: forget() leaves 'after' in usage-share.json and pending() still returns queue",
)
def test_forget_clears_pending_queue_on_success(tmp_path: Path) -> None:
    log, share, clock, posted, deleted = _make_pair(tmp_path)
    share.answer("1")
    _record_message(log, clock)
    assert share.send() is None
    assert len(posted) == 1

    # Queue a second unsent batch, then forget()
    _record_message(log, clock)
    assert len(share.pending()) == 1
    assert share.forget() is None
    assert deleted == [["id-1"]]
    assert share.consent() is False
    assert share.sent_ids() == []
    assert share.pending() == []
    state = json.loads(share.path.read_text(encoding="utf-8"))
    assert state.get("after") is None


@pytest.mark.xfail(
    strict=True,
    reason="Bug 1: forget() when server delete fails still leaves pending queue intact",
)
def test_forget_clears_pending_queue_even_when_server_delete_fails(tmp_path: Path) -> None:
    log, share, clock, _posted, deleted = _make_pair(tmp_path, delete_result="HTTP 503")
    share.answer("1")
    _record_message(log, clock)
    assert share.send() is None
    _record_message(log, clock)
    assert len(share.pending()) == 1

    assert share.forget() == "HTTP 503"
    assert deleted == [["id-1"]]
    assert share.consent() is False
    assert share.sent_ids() == ["id-1"]  # kept so the user can retry server deletion
    assert share.pending() == []
    state = json.loads(share.path.read_text(encoding="utf-8"))
    assert state.get("after") is None


@pytest.mark.xfail(
    strict=True,
    reason="Bug 2: Turn.called() _NAME regex preserves IBANs, phones, emails, and path components",
)
def test_turn_called_strips_pii_paths_iban_phones(tmp_path: Path) -> None:
    log = UsageLog(tmp_path / "usage.jsonl")
    turn = log.turn()
    turn.called(_fake_email(), _fake_unix_path(), "error", _fake_iban_compact())
    turn.called("files", _fake_phone_compact(), "denied", _fake_win_path())
    turn.said("ok")
    assert log.write(turn, None) is True

    raw = log.path.read_text(encoding="utf-8")
    for forbidden in (
        "olena",
        "kovalenko",
        "example.org",
        "tax-2026.pdf",
        _fake_iban_compact(),
        "21000418450200051332",
        "612-555-019",
        "keys.txt",
    ):
        assert forbidden not in raw, f"Turn.called() leaked {forbidden!r}"


@pytest.mark.xfail(
    strict=True,
    reason="Bug 2: UsageLog.write() writes path/target/lang/error without sanitization",
)
def test_usage_log_write_sanitizes_turn_fields_and_error(tmp_path: Path) -> None:
    log = UsageLog(tmp_path / "usage.jsonl")
    turn = log.turn()
    turn.path = f"model {_fake_email()}"
    turn.target = _fake_unix_path()
    turn.lang = _fake_iban_compact()
    turn.said("ok")
    assert log.write(turn, f"Err {_fake_phone()} {_fake_name()}\nFAKE") is True

    raw = log.path.read_text(encoding="utf-8")
    for needle in _all_pii_needles():
        assert needle not in raw, f"UsageLog.write() leaked {needle!r}"
    assert len(raw.splitlines()) == 1


@pytest.mark.xfail(
    strict=True,
    reason="Bug 3: usage_share.line_of() transmits raw unsanitized PII/paths/IBAN/phones",
)
def test_line_of_redacts_pii_paths_iban_phones_from_polluted_record(tmp_path: Path) -> None:
    polluted = {
        "t": 1_800_000_001,
        "path": f"recipe:{_fake_unix_path()}",
        "target": _fake_email(),
        "lang": _fake_phone(),
        "first_s": 0.5,
        "total_s": 1.2,
        "empty": False,
        "error": f"IOError({_fake_iban_compact()}, {_fake_name()})",
        "calls": [f"mail.send {_fake_win_path()}", f"pay.iban {_fake_iban_compact()}"],
    }
    rendered = usage_share.line_of(polluted)
    for needle in _all_pii_needles():
        assert needle not in rendered, f"line_of() leaked {needle!r}"

    # Also verify via full UsageShare.send() on a polluted log file
    log, share, clock, posted, _deleted = _make_pair(tmp_path)
    share.answer("1")
    polluted["t"] = int(clock.now) + 10
    log.path.write_text(json.dumps(polluted) + "\n", encoding="utf-8")
    assert share.send() is None
    assert len(posted) == 1
    for needle in _all_pii_needles():
        assert needle not in posted[0], f"send() leaked {needle!r}"


@pytest.mark.xfail(
    strict=True,
    reason="Bug 3: usage_share.line_of() allows newline injection breaking one-line framing",
)
def test_line_of_prevents_newline_injection() -> None:
    record = {
        "t": 1_800_000_001,
        "path": "model\n2026-01-01T00:00 way=injected",
        "target": "local\rfake",
        "lang": "uk\nru",
        "first_s": 0.1,
        "total_s": 0.2,
        "empty": False,
        "error": "ModelError\n2026-01-01T00:00 way=spoof",
        "calls": ["files.read done\ninjected"],
    }
    rendered = usage_share.line_of(record)
    assert "\n" not in rendered and "\r" not in rendered


@pytest.mark.xfail(
    strict=True,
    reason="Bug 3: line_of() crashes on out-of-range timestamps and treats bool as int",
)
def test_line_of_handles_extreme_and_bool_timestamps() -> None:
    for bad_t in (10**20, -(10**20), True, False):
        rendered = usage_share.line_of({"t": bad_t, "path": "model"})
        assert rendered.startswith("? "), f"Expected '?' timestamp for {bad_t!r}, got {rendered!r}"


@pytest.mark.xfail(
    strict=True,
    reason="Bug 4: UsageLog.write() lacks O_NOFOLLOW and follows symlinks",
)
def test_usage_log_write_refuses_symlink(tmp_path: Path) -> None:
    victim = tmp_path / "victim.txt"
    victim.write_text("ORIGINAL\n", encoding="utf-8")
    link = tmp_path / "usage.jsonl"
    link.symlink_to(victim)

    log = UsageLog(link)
    turn = log.turn()
    turn.said("ok")
    assert log.write(turn, None) is False
    assert victim.read_text(encoding="utf-8") == "ORIGINAL\n"


@pytest.mark.xfail(
    strict=True,
    reason="Bug 4: UsageLog._trim() opens usage.tmp without O_NOFOLLOW",
)
def test_usage_log_trim_refuses_tmp_symlink(tmp_path: Path) -> None:
    victim = tmp_path / "victim.txt"
    victim.write_text("DO_NOT_OVERWRITE\n", encoding="utf-8")
    log = UsageLog(tmp_path / "usage.jsonl")
    log.path.write_text(json.dumps({"t": 1, "path": "model"}) + "\n", encoding="utf-8")
    tmp_link = log.path.with_suffix(".tmp")
    tmp_link.symlink_to(victim)

    with pytest.raises(OSError):
        log._trim()
    assert victim.read_text(encoding="utf-8") == "DO_NOT_OVERWRITE\n"


@pytest.mark.xfail(
    strict=True,
    reason="Bug 4: UsageShare._keep() writes usage-share.tmp with default umask and no O_NOFOLLOW",
)
def test_usage_share_state_file_is_0600_and_refuses_tmp_symlink(tmp_path: Path) -> None:
    _log, share, _clock, _posted, _deleted = _make_pair(tmp_path)
    share.answer("1")
    mode = stat.S_IMODE(share.path.stat().st_mode)
    assert mode == 0o600, f"Expected 0o600 on usage-share.json, got {oct(mode)}"

    victim = tmp_path / "victim-state.txt"
    victim.write_text("KEEP\n", encoding="utf-8")
    tmp_link = share.path.with_suffix(".tmp")
    tmp_link.symlink_to(victim)
    assert share._keep(send=False) is False
    assert victim.read_text(encoding="utf-8") == "KEEP\n"


@pytest.mark.xfail(
    strict=True,
    reason="Bug 4: UsageLog.read() and UsageShare._state() follow symlinks and block on FIFOs",
)
def test_usage_log_and_share_read_refuse_symlink_and_fifo(tmp_path: Path) -> None:
    secret_file = tmp_path / "outside.json"
    secret_file.write_text('{"send": true, "after": 0, "t": 1}\n', encoding="utf-8")

    log_link = tmp_path / "usage.jsonl"
    log_link.symlink_to(secret_file)
    log = UsageLog(log_link)
    assert log.read() == []

    share = UsageShare(UsageLog(tmp_path / "real-usage.jsonl"))
    share.path.symlink_to(secret_file)
    assert share.consent() is None

    fifo_log = tmp_path / "fifo-usage.jsonl"
    os.mkfifo(fifo_log)
    result: list[Any] = []
    reader = threading.Thread(target=lambda: result.append(UsageLog(fifo_log).read()), daemon=True)
    reader.start()
    reader.join(timeout=1.5)
    assert not reader.is_alive(), "UsageLog.read() hung on FIFO"
    assert result == [[]]


@pytest.mark.xfail(
    strict=True,
    reason="Bug 5: UsageShare.send() posts an empty header-only report if a line exceeds MAX_CHARS",
)
def test_send_does_not_post_empty_header_only_report_on_oversize_line(tmp_path: Path) -> None:
    log, share, clock, posted, _deleted = _make_pair(tmp_path)
    share.answer("1")
    oversize = {"t": int(clock.now) + 10, "path": "model", "calls": ["x" * (MAX_CHARS + 500)]}
    log.path.write_text(json.dumps(oversize) + "\n", encoding="utf-8")

    assert share.send() is None
    for chunk in posted:
        assert len(chunk) <= MAX_CHARS
        assert len(chunk.splitlines()) >= 2, "Posted a header-only report with 0 data lines"


@pytest.mark.xfail(
    strict=True,
    reason="Bug 5: send() does not re-check consent between chunks and resurrects after",
)
def test_send_stops_if_consent_revoked_mid_upload(tmp_path: Path) -> None:
    clock = _Clock()
    log = UsageLog(tmp_path / "usage.jsonl", clock=clock)
    posted: list[str] = []

    def post_then_revoke(text: str) -> tuple[str | None, str | None]:
        posted.append(text)
        if len(posted) == 1:
            share.answer("2")  # user revokes consent while chunk 1 is in flight
        return (f"id-{len(posted)}", None)

    share = UsageShare(log, post=post_then_revoke, delete=lambda _ids: None, clock=clock)
    share.answer("1")
    for _ in range(150):
        _record_message(log, clock)

    assert share.send() is None
    assert len(posted) == 1, "Second chunk was posted after consent was revoked"
    assert share.consent() is False
    assert share.pending() == []
    state = json.loads(share.path.read_text(encoding="utf-8"))
    assert state.get("after") is None


@pytest.mark.xfail(
    strict=True,
    reason="Bug 5: pending() accepts bool and non-finite float timestamps",
)
def test_pending_ignores_bool_and_nonfinite_timestamps(tmp_path: Path) -> None:
    log, share, _clock, _posted, _deleted = _make_pair(tmp_path)
    share._keep(send=True, after=0)
    log.path.write_text(
        '{"t": true, "path": "model"}\n'
        '{"t": false, "path": "model"}\n'
        '{"t": Infinity, "path": "model"}\n'
        '{"t": NaN, "path": "model"}\n'
        '{"t": 100, "path": "model"}\n',
        encoding="utf-8",
    )
    rows = share.pending()
    assert [r["t"] for r in rows] == [100]
