# SPDX-License-Identifier: GPL-3.0-or-later
"""The service keeps its line limit, survives deep JSON and keeps its files private."""

from __future__ import annotations

import json
import os
import stat
from pathlib import Path

import pytest
from test_hostile_service import connect, recv_replies, recv_until_close
from test_service import Running, raw_exchange

from gloxi import upgrade
from gloxi.service import MAX_LINE, bind


@pytest.fixture
def running(tmp_path):
    started = []

    def start(*args, **kwargs):
        r = Running(tmp_path, *args, **kwargs)
        started.append(r)
        return r

    yield start
    for r in started:
        r.close()


def test_a_complete_line_over_the_limit_closes_the_connection(running):
    r = running()
    sock = connect(r.path)
    try:
        line = json.dumps({"id": 1, "method": "state", "pad": "A" * (MAX_LINE + 100)})
        sock.sendall(line.encode() + b"\n")
        assert recv_until_close(sock, timeout=3) == b""
    finally:
        sock.close()


def test_json_nested_too_deep_is_bad_json_and_the_connection_lives(running):
    r = running()
    sock = connect(r.path)
    try:
        sock.sendall(b"[" * 100_000 + b"]" * 100_000 + b"\n")
        [bad] = recv_replies(sock, 1, timeout=3)
        assert bad["error"]["code"] in ("bad_json", "bad_request")
        sock.sendall(b'{"id": 2, "method": "state"}\n')
        [good] = recv_replies(sock, 1, timeout=3)
        assert "result" in good
    finally:
        sock.close()
    assert "result" in raw_exchange(r.path, {"id": 3, "method": "state"})[0]


def test_the_speed_test_file_is_private_and_infinity_is_no_speed(tmp_path: Path):
    old = os.umask(0o022)
    try:
        upgrade.save_state(tmp_path, {"tokens_per_second": 9.5})
    finally:
        os.umask(old)
    path = upgrade.state_path(tmp_path)
    assert stat.S_IMODE(path.stat().st_mode) & 0o077 == 0
    path.write_text('{"tokens_per_second": Infinity}', encoding="utf-8")
    assert upgrade.load_state(tmp_path) == {}


def test_bind_narrows_its_own_folder_that_others_could_write(tmp_path: Path):
    mine = tmp_path / "mine"
    mine.mkdir()
    os.chmod(mine, 0o777)
    sock = bind(mine / "gloxi.sock")
    sock.close()
    assert stat.S_IMODE(mine.stat().st_mode) == 0o700
