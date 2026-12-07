# SPDX-License-Identifier: Apache-2.0
"""Read and change Gloxi's [network] live_data through the settings program (D145).

No real network. These tests cover the file backend on their own. Tests that
need the hook on Settings / the server (get, set_network_live_data, R2) skip
when that hook is not applied.
"""

from __future__ import annotations

import inspect
from pathlib import Path

import pytest

from vilna_mcp_settings.gloxi_network import (
    DEFAULT,
    ENV_NAME,
    KEY,
    MODES,
    SCHEMA,
    GloxiConfigBackend,
    NetworkLiveError,
    config_path,
    env_mode,
    parse_mode,
    read_file_mode,
    write_file_mode,
)


def test_default_is_never():
    assert DEFAULT == "never"
    assert MODES == ("never", "ask")
    assert parse_mode(None, default=DEFAULT) == "never"


@pytest.mark.parametrize("value", ["always", "true", "honest", "Never", "on", 1, True])
def test_unknown_values_are_rejected(value):
    with pytest.raises(NetworkLiveError, match="never, ask"):
        parse_mode(value)


def test_config_path_follows_xdg(tmp_path):
    assert config_path({"XDG_CONFIG_HOME": str(tmp_path)}) == tmp_path / "gloxi" / "config.toml"


def test_env_mode_is_none_when_unset_and_parses_when_set():
    assert env_mode({}) is None
    assert env_mode({ENV_NAME: ""}) is None
    assert env_mode({ENV_NAME: "ask"}) == "ask"
    with pytest.raises(NetworkLiveError):
        env_mode({ENV_NAME: "always"})


def test_memory_backend_reads_and_writes_without_a_file():
    store = GloxiConfigBackend(memory={})
    assert store.get(SCHEMA, KEY) == "never"
    store.set(SCHEMA, KEY, "ask")
    assert store.get(SCHEMA, KEY) == "ask"
    assert store.get("org.gnome.desktop.interface", "color-scheme") is None
    with pytest.raises(NetworkLiveError):
        store.set("org.gnome.desktop.interface", "color-scheme", "ask")
    with pytest.raises(NetworkLiveError):
        store.set(SCHEMA, KEY, "always")


def test_file_backend_writes_only_the_network_key(tmp_path):
    path = tmp_path / "gloxi" / "config.toml"
    path.parent.mkdir()
    path.write_text('[chat]\nlive_data = "honest"\n', encoding="utf-8")
    backend = GloxiConfigBackend(path, env={})
    assert backend.get(SCHEMA, KEY) == "never"
    backend.set(SCHEMA, KEY, "ask")
    text = path.read_text(encoding="utf-8")
    assert '[chat]\nlive_data = "honest"' in text
    assert "[network]" in text
    assert 'live_data = "ask"' in text
    assert read_file_mode(path) == "ask"
    assert backend.get(SCHEMA, KEY) == "ask"


def test_environment_overrides_the_file_for_reading(tmp_path):
    path = tmp_path / "config.toml"
    write_file_mode(path, "ask")
    backend = GloxiConfigBackend(path, env={ENV_NAME: "never"})
    assert backend.get(SCHEMA, KEY) == "never"
    assert backend.env_overrides() is True
    # A change is still stored in the file.
    backend.set(SCHEMA, KEY, "ask")
    assert read_file_mode(path) == "ask"
    # But the effective value is still the environment.
    assert backend.get(SCHEMA, KEY) == "never"


def test_memory_backend_is_not_overridden_by_the_environment():
    store = GloxiConfigBackend(memory={KEY: "ask"}, env={ENV_NAME: "never"})
    assert store.get(SCHEMA, KEY) == "ask"
    assert store.env_overrides() is False


def test_write_rejects_a_directory_and_broken_toml(tmp_path):
    folder = tmp_path / "dir"
    folder.mkdir()
    with pytest.raises(NetworkLiveError, match="not a file"):
        write_file_mode(folder, "ask")
    broken = tmp_path / "broken.toml"
    broken.write_text("[network\n", encoding="utf-8")
    with pytest.raises(NetworkLiveError):
        write_file_mode(broken, "ask")
    assert broken.read_text(encoding="utf-8") == "[network\n"


# -- hook on Settings / the MCP server, skipped without the D145 diff ----------------------


def _settings_has_hook() -> bool:
    try:
        from vilna_mcp_settings.settings import Settings
    except ImportError:
        return False
    return "set_network_live_data" in getattr(Settings, "__dict__", {}) or hasattr(
        Settings, "set_network_live_data"
    )


needs_hook = pytest.mark.skipif(
    not _settings_has_hook(),
    reason="needs the D145 mcp/settings hook",
)


@needs_hook
def test_get_includes_the_network_mode(tmp_path):
    from vilna_mcp_settings.server import Server, demo_backend, demo_sound
    from vilna_mcp_settings.settings import Settings

    network = GloxiConfigBackend(memory={KEY: "ask"})
    settings = _make_settings(Settings, demo_backend(), demo_sound(), network)
    out = settings.get()
    assert out["values"]["network_live_data"] == "ask"
    result = Server(settings).call("get", {})
    assert result["isError"] is False
    assert result["structuredContent"]["values"]["network_live_data"] == "ask"


@needs_hook
def test_set_network_live_data_is_undoable_and_explains(tmp_path):
    from vilna_mcp_settings.server import Server, demo_backend, demo_sound
    from vilna_mcp_settings.settings import Settings

    network = GloxiConfigBackend(memory={KEY: "never"})
    settings = _make_settings(Settings, demo_backend(), demo_sound(), network)
    server = Server(settings)
    out = server.call("set_network_live_data", {"mode": "ask"})
    assert out["isError"] is False
    result = out["structuredContent"]
    assert result["changed"]["network_live_data"] == "ask"
    assert result["before"]["network_live_data"] == "never"
    assert result["undo_arguments"] == {"values": {"network_live_data": "never"}}
    assert settings.get()["values"]["network_live_data"] == "ask"
    undo = server.call("restore", result["undo_arguments"])
    assert undo["isError"] is False
    assert settings.get()["values"]["network_live_data"] == "never"


@needs_hook
def test_set_rejects_an_unknown_mode():
    from vilna_mcp_settings.server import Server, demo_backend, demo_sound
    from vilna_mcp_settings.settings import Settings

    network = GloxiConfigBackend(memory={KEY: "never"})
    settings = _make_settings(Settings, demo_backend(), demo_sound(), network)
    server = Server(settings)
    out = server.call("set_network_live_data", {"mode": "always"})
    assert out["isError"] is True
    assert settings.get()["values"]["network_live_data"] == "never"


@needs_hook
def test_manifest_marks_the_change_as_r2_with_an_explanation():
    import tomllib

    # The manifest next to this package in the Vilna checkout.
    root = Path(__file__).resolve().parents[3]
    path = root / "sandro" / "src" / "sandro" / "manifests" / "org.vilna.mcp.settings.toml"
    if not path.is_file():
        pytest.skip("no settings manifest next to this package")
    data = tomllib.loads(path.read_text(encoding="utf-8"))
    ops = data["operations"]
    assert ops["get"]["level"] == "R0"
    change = ops["set_network_live_data"]
    assert change["level"] == "R2"
    assert change.get("undoable") is True
    summary = change.get("summary", "")
    assert summary
    assert "internet" in summary.lower() or "weather" in summary.lower()


def _make_settings(Settings, backend, sound, network):
    init = inspect.signature(Settings.__init__)
    if "network" in init.parameters:
        return Settings(backend, sound, network=network)
    settings = Settings(backend, sound)
    settings.network = network
    return settings
