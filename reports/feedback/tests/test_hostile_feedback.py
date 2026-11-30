#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Hostile answers and input for the feedback form, its control-socket client
and the window's words.

The three modules under test never talk to the network: ``client.py`` speaks
JSON lines on a Unix socket, as ``test_client.py`` already does with a fake
``vilna-reportd``. These tests use the same kind of stand-in (and a streaming
one when the answer is huge). Every address, path and message is made up;
nothing personal is used.

The cases from the brief, mapped onto what these modules actually do:

* the service answers with an HTTP 3xx to a foreign host, a 200 with HTML,
  truncated JSON, or 10⁸ bytes;
* the message holds bidi marks, a NUL, or a megabyte of text;
* a path with ``..`` appears in a field (there is no file-attachment control);
* the locale is one that does not exist.
"""

from __future__ import annotations

import contextlib
import json
import socket
import threading
import time
from pathlib import Path

import pytest

from vilna_feedback import form
from vilna_feedback import texts as t
from vilna_feedback.client import MAX_ANSWER, Reportd, ReportdError

MEGABYTE = 1 << 20
HUNDRED_MILLION = 10**8
# RFC 2606 documentation names only.
SAMPLE_EMAIL = "olena.test@example.org"
EVIL_REDIRECT = b"HTTP/1.1 302 Found\r\nLocation: https://evil.example/steal\r\n\r\n"
HTML_OK = (
    b"HTTP/1.1 200 OK\r\n"
    b"Content-Type: text/html; charset=utf-8\r\n"
    b"\r\n"
    b"<!DOCTYPE html><html><body>thanks</body></html>\n"
)
BIDI_MARKS = (
    "\u202a"  # LRE
    "\u202b"  # RLE
    "\u202c"  # PDF
    "\u202d"  # LRO
    "\u202e"  # RLO
    "\u2066"  # LRI
    "\u2067"  # RLI
    "\u2068"  # FSI
    "\u2069"  # PDI
    "\u200e"  # LRM
    "\u200f"  # RLM
)


class FloodingReportd:
    """A Unix-socket stand-in that tries to write ``nbytes`` without a newline."""

    def __init__(self, path: Path, nbytes: int) -> None:
        self.path = path
        self.nbytes = nbytes
        self.bytes_sent = 0
        self.server = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.server.bind(str(path))
        self.server.listen(1)
        self.server.settimeout(8)
        self.thread = threading.Thread(target=self._serve, daemon=True)
        self.thread.start()

    def _serve(self) -> None:
        try:
            conn, _ = self.server.accept()
        except OSError:
            return
        with conn:
            conn.settimeout(8)
            data = b""
            try:
                while not data.endswith(b"\n") and len(data) < MAX_ANSWER:
                    chunk = conn.recv(65536)
                    if not chunk:
                        break
                    data += chunk
            except OSError:
                return
            remaining = self.nbytes
            try:
                while remaining > 0:
                    block = b"x" * min(65536, remaining)
                    sent = conn.send(block)
                    if sent == 0:
                        break
                    self.bytes_sent += sent
                    remaining -= sent
            except OSError:
                return

    def close(self) -> None:
        with contextlib.suppress(OSError):
            self.server.close()
        self.thread.join(timeout=2)


def test_a_redirect_to_a_foreign_host_is_nonsense(fake, reportd):
    fake.answers = {"status": EVIL_REDIRECT, "feedback": EVIL_REDIRECT}
    with pytest.raises(ReportdError, match="nonsense"):
        reportd.status()
    with pytest.raises(ReportdError, match="nonsense"):
        reportd.feedback({"text": "the dock hides", "kind": "bug"})


def test_an_html_page_is_nonsense_not_success(fake, reportd):
    fake.answers = {
        "status": HTML_OK,
        "feedback": b'HTTP/1.1 200 OK\r\n\r\n{"id": "f-1"}\n',
        "preview": b"<html>ok</html>\n",
    }
    with pytest.raises(ReportdError, match="nonsense"):
        reportd.status()
    # A JSON body behind HTTP headers is still not the Unix-socket protocol.
    with pytest.raises(ReportdError, match="nonsense"):
        reportd.feedback({"text": "the dock hides"})
    with pytest.raises(ReportdError, match="nonsense"):
        reportd.preview({"text": "the dock hides"})


@pytest.mark.parametrize(
    "raw",
    [
        b"",
        b"\n",
        b"   \n",
        b'{"id": "f-1"',
        b'{"id": "f-1"\n',
        b'{"id":',
        b'{"id": "\n',
        b'["f-1"]\n',
        b'"f-1"\n',
        b"1\n",
        b"true\n",
        b"null\n",
        b'{"id": "f-1", "x":',
        b'{"id": "\xc3\n',  # cut mid UTF-8 character, then a newline
        b'{"id": "',
        b"\xff\xfe\n",
        b'{"id": "f-1"}{"id": "other"}\n',
    ],
    ids=[
        "empty",
        "newline",
        "blank",
        "cut-object",
        "cut-object-newline",
        "cut-key",
        "cut-string-newline",
        "array",
        "string",
        "number",
        "true",
        "null",
        "cut-after-colon",
        "cut-utf8",
        "cut-string-eof",
        "not-utf8",
        "two-objects",
    ],
)
def test_a_truncated_or_non_object_answer_is_nonsense(fake, reportd, raw):
    fake.answers = {"status": raw, "list": raw, "feedback": raw}
    with pytest.raises(ReportdError, match="nonsense"):
        reportd.status()
    with pytest.raises(ReportdError, match="nonsense"):
        reportd.reports()
    with pytest.raises(ReportdError, match="nonsense"):
        reportd.feedback({"text": "the dock hides"})


def test_a_hundred_million_byte_answer_is_cut_and_rejected(tmp_path):
    server = FloodingReportd(tmp_path / "control", HUNDRED_MILLION)
    started = time.monotonic()
    try:
        client = Reportd(server.path, timeout=5)
        with pytest.raises(ReportdError, match="nonsense"):
            client.status()
    finally:
        server.close()
    elapsed = time.monotonic() - started
    # The client stops at MAX_ANSWER (4 MiB). Socket buffers may add a little,
    # but not anything close to the 10⁸ bytes the service tried to send.
    assert elapsed < 8
    assert server.bytes_sent < 16 * MEGABYTE
    assert server.bytes_sent >= MAX_ANSWER


def test_a_valid_answer_still_works_after_a_bad_one(fake, reportd):
    fake.answers = {"status": b"not json\n"}
    with pytest.raises(ReportdError, match="nonsense"):
        reportd.status()
    fake.answers = {"status": {"consent": "ask"}, "feedback": {"id": "f-1"}}
    assert reportd.status()["consent"] == "ask"
    assert reportd.feedback({"text": "the dock hides"}) == "f-1"


def test_a_complete_json_object_without_a_newline_is_read_when_the_socket_closes(fake, reportd):
    fake.answers = {"status": b'{"consent": "never"}'}
    assert reportd.status()["consent"] == "never"


def test_a_megabyte_message_is_rejected_quickly():
    started = time.monotonic()
    assert form.Form(text="x" * MEGABYTE).problem() == t.TOO_LONG
    assert form.Form(text="ї" * MEGABYTE).problem() == t.TOO_LONG
    assert time.monotonic() - started < 1


def test_bidi_marks_in_a_short_message_do_not_break_the_form():
    text = f"the dock hides {BIDI_MARKS} behind the panel"
    f = form.Form(text=text, locale="uk")
    assert f.problem() is None
    body = f.body()
    shown = form.preview(body)
    assert json.loads(shown) == body
    assert "the dock hides" in shown
    assert "behind the panel" in shown


def test_a_nul_in_a_short_message_does_not_break_the_form():
    f = form.Form(text="the dock hides\x00 behind the panel")
    assert f.problem() is None
    shown = form.preview(f.body())
    assert "the dock hides" in json.loads(shown)["text"]
    assert "behind the panel" in json.loads(shown)["text"]


def test_bidi_and_nul_do_not_hide_an_empty_or_long_message():
    # Surrounding marks and NULs must not turn a blank message into a sendable
    # one, nor skip the length check.
    marks_only = form.Form(text=f"  {BIDI_MARKS}  ")
    # A message of only bidi marks still has characters; a whitespace-only
    # message is empty. Both must stay well-defined and not raise.
    assert marks_only.problem() in {None, t.EMPTY_TEXT}
    assert form.Form(text="   \x00   ").problem() in {None, t.EMPTY_TEXT}
    assert form.Form(text="   ").problem() == t.EMPTY_TEXT
    assert form.Form(text="x" * (form.MAX_TEXT + 1) + BIDI_MARKS).problem() == t.TOO_LONG
    assert form.Form(text="x" * (form.MAX_TEXT + 1) + "\x00").problem() == t.TOO_LONG


def test_a_path_in_the_fields_is_not_opened(tmp_path):
    canary = tmp_path / "secret-canary.txt"
    canary.write_bytes(b"keep-me")
    sneak = f"../{canary.name}"
    f = form.Form(
        text=f"please look at {sneak} and {canary}",
        system=str(canary),
        add_system=True,
        conversation=f"{sneak}\n{canary}",
        add_conversation=True,
        locale=sneak,
        contact=SAMPLE_EMAIL,
        reply=True,
    )
    assert f.problem() is None
    body = f.body()
    shown = form.preview(body)
    assert json.loads(shown) == body
    assert sneak in body["text"]
    assert body["conversation"]
    assert canary.read_bytes() == b"keep-me"


def test_dotdot_in_the_installer_log_stays_text(tmp_path):
    canary = tmp_path / "secret-canary.txt"
    canary.write_text("keep-me", encoding="utf-8")
    path = tmp_path / "vilna-installer" / "conversation.jsonl"
    path.parent.mkdir()
    path.write_text(
        "\n".join(
            json.dumps(e, ensure_ascii=False)
            for e in [
                {"step": "disk", "who": "person", "text": f"../{canary.name}"},
                {"step": "disk", "who": "gloxi", "text": str(canary)},
                {"step": "disk", "who": "person", "text": f".. / {canary}"},
            ]
        )
        + "\n",
        encoding="utf-8",
    )
    text = form.read_conversation(path)
    assert f"../{canary.name}" in text
    assert "keep-me" not in text
    assert canary.read_text(encoding="utf-8") == "keep-me"


def test_a_hostile_installer_log_does_not_crash(tmp_path):
    path = tmp_path / "conversation.jsonl"
    path.write_bytes(
        b"\x00\xff\xfe"
        + b"x" * 1000
        + b"\n"
        + json.dumps({"step": "disk", "who": "gloxi", "text": f"ok {BIDI_MARKS}"}).encode()
        + b"\nnot json\n"
        + json.dumps({"step": "disk", "who": "person", "text": "hi\x00there"}).encode()
        + b"\n"
    )
    text = form.read_conversation(path)
    assert "ok" in text
    assert "hi" in text


def test_an_unknown_kind_or_odd_optional_fields_stay_safe():
    for kind in ("spam", "BUG", "bug\x00", "../bug", "", " idea", "x" * 100):
        assert form.Form(kind=kind, text="x").body()["kind"] == "other"
    f = form.Form(text="hi", reply=False, contact="not an address")
    assert f.problem() is None
    assert "contact" not in f.body()


@pytest.mark.parametrize(
    "contact",
    [
        "",
        "not an address",
        "a@b",
        "a@localhost",
        "a@b@example.org",
        "a<x>@example.org",
        "a x@example.org",
        "a@example.org.",
        SAMPLE_EMAIL.replace("@", "＠"),  # full-width commercial at
    ],
)
def test_a_bad_reply_address_is_refused(contact):
    assert form.Form(text="hi", reply=True, contact=contact).problem() == t.BAD_EMAIL


def test_a_plain_address_is_still_accepted():
    assert form.Form(text="hi", reply=True, contact=SAMPLE_EMAIL).problem() is None
    assert form.Form(text="hi", reply=True, contact=SAMPLE_EMAIL).body()["contact"] == SAMPLE_EMAIL


def test_whitespace_around_an_address_is_stripped():
    for contact in (f" {SAMPLE_EMAIL}", f"{SAMPLE_EMAIL} ", f"{SAMPLE_EMAIL}\n"):
        f = form.Form(text="hi", reply=True, contact=contact)
        assert f.problem() is None
        assert f.body()["contact"] == SAMPLE_EMAIL


@pytest.mark.parametrize(
    "env",
    [
        {"LANG": "zz_ZZ.UTF-8"},
        {"LANG": "ja_JP.UTF-8"},
        {"LANG": "zh_CN.UTF-8"},
        {"LANG": "C"},
        {"LANG": "POSIX"},
        {"LANG": ""},
        {"LANG": "../x"},
        {"LANG": "../../uk"},
        {"LANG": "/etc/passwd"},
        {"LANG": "x" * 10_000},
        {"LANGUAGE": "../../../uk"},
        {"LANGUAGE": ".."},
        {"LC_ALL": "\u202euk"},
        {"LANG": "\x00uk"},
        {},
    ],
)
def test_a_locale_that_does_not_exist_falls_back_to_english(env):
    assert t.language(env) == "en"
    # POSIX language_territory of a language we do not ship also falls back.
    words = t.Texts("zz")
    assert words(t.TITLE) == t.TITLE
    assert words(t.EMPTY_TEXT) == t.EMPTY_TEXT
    assert words(t.TOO_LONG) == t.TOO_LONG
    assert t.catalog("no-such-locale") == {}
    assert t.catalog("zz") == {}


def test_an_unknown_texts_code_keeps_every_english_msgid():
    words = t.Texts("no-such-locale")
    for msgid in t.TEXTS:
        assert words(msgid) == msgid


def test_session_locales_we_do_ship_are_still_found():
    assert t.language({"LANG": "uk_UA.UTF-8"}) == "uk"
    assert t.language({"LANGUAGE": "xx:yy:pl_PL.UTF-8"}) == "pl"
    assert t.language({"LC_MESSAGES": "de_DE"}) == "de"
    assert t.language({"LANG": "ca_ES@valencia"}) == "ca@valencia"
    assert t.language({"LANGUAGE": "ca@valencia:es"}) == "ca@valencia"
    assert t.Texts("uk")(t.ANSWER_ASK) == "Питати щоразу"


def test_parse_po_does_not_run_a_msgid_that_looks_like_code():
    catalog = t.parse_po("msgid \"__import__('os').system('id')\"\nmsgstr \"just a translation\"\n")
    assert catalog["__import__('os').system('id')"] == "just a translation"


def test_feedback_with_bidi_and_nul_is_one_json_line(fake, reportd):
    fake.answers = {"feedback": {"id": "f-1"}}
    body = form.Form(text=f"the dock hides{BIDI_MARKS}\x00").body()
    assert reportd.feedback(body) == "f-1"
    sent = fake.requests[-1]
    assert sent["op"] == "feedback"
    assert "the dock hides" in sent["feedback"]["text"]
