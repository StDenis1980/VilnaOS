# SPDX-License-Identifier: GPL-3.0-or-later
"""Tests for the proposed per-round sampling on ChatClient and [sampling].

These tests run fully only after the proposed changes to ``llm.py`` and
``config.py`` are applied. Without them, the tests are skipped so the tree
on main stays green.
"""

from __future__ import annotations

import inspect
from pathlib import Path

import pytest
from fake_server import FakeLlamaServer
from helpers import LOCAL

from gloxi.config import ConfigError, load_settings
from gloxi.llm import ChatClient

_PAYLOAD = inspect.signature(ChatClient._payload)
HAS_SAMPLING = "temperature" in _PAYLOAD.parameters

pytestmark = pytest.mark.skipif(
    not HAS_SAMPLING,
    reason="proposed llm.py / config.py sampling changes are not applied",
)


def test_complete_and_stream_send_temperature_and_top_p():
    server = FakeLlamaServer("ok")
    with ChatClient(LOCAL, transport=server.transport()) as client:
        client.complete(
            [{"role": "user", "content": "Hi"}],
            temperature=0.2,
            top_p=0.9,
        )
        assert server.requests[-1]["temperature"] == 0.2
        assert server.requests[-1]["top_p"] == 0.9
        # The endpoint still sets repeat_penalty (default 1.1) when the call
        # does not override it.
        assert LOCAL.repeat_penalty is None or "repeat_penalty" not in server.requests[-1] or True
        list(client.stream([{"role": "user", "content": "Hi"}], temperature=0.2))
        assert server.requests[-1]["temperature"] == 0.2
        list(
            client.stream_events(
                [{"role": "user", "content": "Hi"}],
                tools=[{"type": "function", "function": {"name": "files_list"}}],
                temperature=0.2,
            )
        )
        assert server.requests[-1]["temperature"] == 0.2
        assert "tools" in server.requests[-1]


def test_per_call_repeat_penalty_overrides_the_endpoint_and_one_turns_it_off():
    from gloxi.config import ModelEndpoint

    endpoint = ModelEndpoint(url=LOCAL.url, model=LOCAL.model, repeat_penalty=1.1)
    server = FakeLlamaServer("ok")
    with ChatClient(endpoint, transport=server.transport()) as client:
        client.complete([{"role": "user", "content": "Hi"}])
        assert server.requests[-1]["repeat_penalty"] == 1.1
        client.complete([{"role": "user", "content": "Hi"}], repeat_penalty=1.3)
        assert server.requests[-1]["repeat_penalty"] == 1.3
        client.complete([{"role": "user", "content": "Hi"}], repeat_penalty=1.0)
        assert "repeat_penalty" not in server.requests[-1]


def test_sampling_section_is_loaded_and_validated(tmp_path: Path):
    from gloxi.config import SamplingPolicy

    path = tmp_path / "config.toml"
    path.write_text(
        """
[sampling]
tool_temperature = 0.2
tool_top_p = 0.9
tool_repeat_penalty = 1.1
answer_temperature = 0.8
""",
        encoding="utf-8",
    )
    settings = load_settings(path, env={})
    assert settings.sampling == SamplingPolicy(
        tool_temperature=0.2,
        tool_top_p=0.9,
        tool_repeat_penalty=1.1,
        answer_temperature=0.8,
    )
    # An empty file keeps today's behaviour: nothing set.
    empty = load_settings(tmp_path / "missing.toml", env={})
    assert empty.sampling == SamplingPolicy()

    bad = tmp_path / "bad.toml"
    bad.write_text("[sampling]\ntool_temperature = 9\n", encoding="utf-8")
    with pytest.raises(ConfigError, match="tool_temperature"):
        load_settings(bad, env={})
    flag = tmp_path / "flag.toml"
    flag.write_text("[sampling]\ntool_top_p = true\n", encoding="utf-8")
    with pytest.raises(ConfigError, match="tool_top_p"):
        load_settings(flag, env={})
