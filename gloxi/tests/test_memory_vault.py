# SPDX-License-Identifier: GPL-3.0-or-later
"""The memory file is sealed, and erasing it never depends on the key (ADR 0040)."""

from __future__ import annotations

import io

import pytest
from helpers import FakeKeys

from gloxi.memory import LOCKED, NO_KEYSTORE, Memory, cli_main
from gloxi.memory_vault import MAGIC, SecretToolKeys, VaultError, seal, unseal

FACT = "my cat is called Murka"
OTHER_KEY = bytes(reversed(range(32)))


def sealed(tmp_path, keys=None, **kwargs):
    return Memory(tmp_path / "memory.json", keystore=keys or FakeKeys(), **kwargs)


def test_the_file_on_disk_does_not_show_the_fact(tmp_path):
    mem = sealed(tmp_path)
    assert mem.remember(FACT).ok
    raw = mem.path.read_bytes()
    assert raw.startswith(MAGIC)
    assert b"Murka" not in raw
    assert mem.facts() == [FACT]


def test_each_write_uses_a_new_nonce(tmp_path):
    mem = sealed(tmp_path)
    mem.remember(FACT)
    first = mem.path.read_bytes()
    mem.remember("I like green tea")
    assert (
        mem.path.read_bytes()[len(MAGIC) : len(MAGIC) + 12] != first[len(MAGIC) : len(MAGIC) + 12]
    )


def test_a_changed_file_is_not_read(tmp_path):
    mem = sealed(tmp_path)
    mem.remember(FACT)
    raw = bytearray(mem.path.read_bytes())
    raw[-1] ^= 1
    mem.path.write_bytes(bytes(raw))
    out = mem.list_outcome()
    assert not out.ok and out.message == LOCKED


def test_a_wrong_key_does_not_overwrite_the_file(tmp_path):
    mem = sealed(tmp_path)
    mem.remember(FACT)
    before = mem.path.read_bytes()
    other = sealed(tmp_path, FakeKeys(OTHER_KEY))
    assert other.remember("another fact").message == LOCKED
    assert mem.path.read_bytes() == before


def test_without_a_key_store_nothing_is_written(tmp_path):
    mem = sealed(tmp_path, FakeKeys(broken=True))
    out = mem.remember(FACT)
    assert not out.ok and out.message == NO_KEYSTORE
    assert not mem.path.exists()


def test_an_old_plain_file_is_sealed_on_the_next_write(tmp_path):
    path = tmp_path / "memory.json"
    Memory(path).remember(FACT)  # the old, unsealed format
    assert b"Murka" in path.read_bytes()
    mem = Memory(path, keystore=FakeKeys())
    assert mem.facts() == [FACT]
    mem.remember("I like green tea")
    assert b"Murka" not in path.read_bytes()
    assert mem.facts() == [FACT, "I like green tea"]


def test_clear_erases_even_when_the_key_is_lost(tmp_path):
    mem = sealed(tmp_path)
    mem.remember(FACT)
    lost = sealed(tmp_path, FakeKeys(OTHER_KEY))
    assert lost.clear().ok
    assert not lost.path.exists()


def test_cli_status_says_whether_the_file_is_sealed(tmp_path):
    mem = sealed(tmp_path)
    mem.remember(FACT)
    out = io.StringIO()
    assert cli_main("status", out=out, path=mem.path, keystore=mem.keystore) == 0
    assert "sealed" in out.getvalue() and "NOT" not in out.getvalue()


def test_blob_roundtrip_and_short_blob():
    key = bytes(range(32))
    assert unseal(seal(b"x", key), key) == b"x"
    with pytest.raises(VaultError):
        unseal(MAGIC + b"short", key)


def test_secret_tool_keys_are_stored_and_read_back():
    stored = {}

    def run(cmd, input=None, **_):
        class Done:
            returncode = 0
            stdout = b""

        d = Done()
        if cmd[1] == "store":
            stored["v"] = input
        elif "v" in stored:
            d.stdout = stored["v"]
        else:
            d.returncode = 1
        return d

    keys = SecretToolKeys(run=run)
    assert keys.get() is None
    made = keys.create()
    assert keys.get() == made


def test_chat_answers_memory_commands_itself_and_keeps_them_out_of_history(tmp_path):
    from fake_server import FakeLlamaServer
    from helpers import ask, make_router

    from gloxi.chat import Conversation

    mem = sealed(tmp_path, enabled=True)
    local = FakeLlamaServer(["model answer"])
    conv = Conversation(make_router(local), "SYS", memory=mem)
    answer = ask(conv, f"remember that {FACT}")
    assert answer and answer != "model answer"
    assert mem.facts() == [FACT]
    assert conv.history == []
    assert FACT in conv.system("local")
    assert FACT not in conv.system("cloud")
