# SPDX-License-Identifier: GPL-3.0-or-later
"""Hostile and edge-case tests for ``gloxi.config`` and ``gloxi.config_edit`` (D228).

Strictly offline: stdlib and pytest only, no network, no root, all data invented.
Genuine bugs in ``origin/main`` are marked ``xfail(strict=True)`` rather than hidden.
"""

from __future__ import annotations

import ast
import os
import stat
import threading
import time
import tomllib
from pathlib import Path

import pytest

from gloxi import config_edit
from gloxi.config import DEFAULT_APPS_PORT, ConfigError, load_settings
from gloxi.config_edit import set_flag

_NETWORK_MODULES = frozenset(
    {"aiohttp", "ftplib", "http", "httpx", "requests", "socket", "urllib", "urllib3"}
)


def _write_bytes(path: Path, payload: bytes) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(payload)
    return path


def _write_text(path: Path, text: str) -> Path:
    return _write_bytes(path, text.encode("utf-8"))


def _temp_files(folder: Path) -> list[Path]:
    if not folder.exists():
        return []
    return [p for p in folder.iterdir() if p.name.startswith(".config-")]


# ---------------------------------------------------------------------------
# 1. Round-trip preservation of comments, formatting, ordering, unknown keys
# ---------------------------------------------------------------------------


def test_round_trip_preserves_comments_order_indentation_and_unknown_sections(tmp_path: Path):
    original = (
        "# Top-level banner comment (UK: налаштування, ES: configuración)\n"
        'system_prompt = "Invented prompt"\n'
        "\n"
        "[local] # local section comment\n"
        'model = "demo-model"  # inline model comment\n'
        "\n"
        "[custom_plugin]\n"
        'label = "keep-me"\n'
        "values = [1, 2, 3]\n"
        "\n"
        "[memory]\n"
        "  # Indented note before the switch\n"
        "  enabled = false  # keep this inline note\n"
        "  share_with_cloud = false\n"
        '  extra_unknown = "still-here"\n'
        "\n"
        "[memory.notes]\n"
        'tag = "nested"\n'
        "\n"
        "[tools]\n"
        "enabled = true\n"
    )
    path = _write_text(tmp_path / "gloxi" / "config.toml", original)
    set_flag("memory", "enabled", True, path)
    updated = path.read_text(encoding="utf-8")

    assert "# Top-level banner comment (UK: налаштування, ES: configuración)" in updated
    assert "[local] # local section comment" in updated
    assert "# inline model comment" in updated
    assert "  # Indented note before the switch" in updated
    assert "  enabled = true  # keep this inline note" in updated
    assert updated.index("[local]") < updated.index("[custom_plugin]") < updated.index("[memory]")
    assert updated.index("[memory]") < updated.index("[memory.notes]") < updated.index("[tools]")

    parsed = tomllib.loads(updated)
    assert parsed["custom_plugin"] == {"label": "keep-me", "values": [1, 2, 3]}
    assert parsed["memory"]["enabled"] is True
    assert parsed["memory"]["share_with_cloud"] is False
    assert parsed["memory"]["extra_unknown"] == "still-here"
    assert parsed["memory"]["notes"] == {"tag": "nested"}
    assert load_settings(path, env={}).memory_enabled is True


def test_commented_out_key_and_prefix_similar_key_are_untouched(tmp_path: Path):
    original = "[memory]\n# enabled = false\nenabled_extra = false\nshare_with_cloud = false\n"
    path = _write_text(tmp_path / "config.toml", original)
    set_flag("memory", "enabled", True, path)
    updated = path.read_text(encoding="utf-8")

    assert "# enabled = false" in updated
    assert "enabled_extra = false" in updated
    parsed = tomllib.loads(updated)
    assert parsed["memory"] == {
        "enabled": True,
        "enabled_extra": False,
        "share_with_cloud": False,
    }


def test_consecutive_toggles_are_idempotent_and_keep_comments(tmp_path: Path):
    original = "# header\n[memory]\nenabled = false  # toggle me\n"
    path = _write_text(tmp_path / "config.toml", original)

    set_flag("memory", "enabled", True, path)
    after_true = path.read_text(encoding="utf-8")
    set_flag("memory", "enabled", True, path)
    assert path.read_text(encoding="utf-8") == after_true

    set_flag("memory", "enabled", False, path)
    assert path.read_text(encoding="utf-8") == original


@pytest.mark.parametrize("initial", ["", "   \n\n", "# only comments\n# second line\n"])
def test_editing_empty_or_comment_only_file_creates_table_and_preserves_header(
    tmp_path: Path, initial: str
):
    path = _write_text(tmp_path / "config.toml", initial)
    set_flag("memory", "enabled", False, path)
    updated = path.read_text(encoding="utf-8")
    if "# only comments" in initial:
        assert "# only comments" in updated
        assert "# second line" in updated
    assert load_settings(path, env={}).memory_enabled is False


def test_crlf_and_unicode_comments_round_trip_cleanly(tmp_path: Path):
    original = "# Привіт\r\n[memory]\r\nenabled = false # ¡Hola!\r\n[tools]\r\nnews = false\r\n"
    path = _write_bytes(tmp_path / "config.toml", original.encode("utf-8"))
    set_flag("memory", "enabled", True, path)
    updated = path.read_text(encoding="utf-8")
    assert "# Привіт" in updated
    assert "# ¡Hola!" in updated
    assert load_settings(path, env={}).memory_enabled is True
    assert load_settings(path, env={}).tools_news is False


def test_set_flag_with_default_path_uses_xdg_config_home(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "xdg"))
    set_flag("memory", "enabled", False)
    expected = tmp_path / "xdg" / "gloxi" / "config.toml"
    assert expected.is_file()
    assert load_settings(expected, env={}).memory_enabled is False


def test_adding_key_to_existing_table_preserves_following_tables_and_comments(tmp_path: Path):
    original = (
        "[memory]\n"
        "share_with_cloud = false  # stay off\n"
        "# trailing note in memory\n"
        "\n"
        "[tools]\n"
        "enabled = false\n"
    )
    path = _write_text(tmp_path / "config.toml", original)
    set_flag("memory", "enabled", True, path)
    updated = path.read_text(encoding="utf-8")

    assert "# stay off" in updated
    assert "# trailing note in memory" in updated
    parsed = tomllib.loads(updated)
    assert parsed["memory"] == {"share_with_cloud": False, "enabled": True}
    assert parsed["tools"] == {"enabled": False}


def test_editing_unknown_section_creates_valid_toml_without_affecting_known_settings(
    tmp_path: Path,
):
    path = _write_text(tmp_path / "config.toml", "[memory]\nenabled = false\n")
    set_flag("experimental_feature", "active", True, path)
    parsed = tomllib.loads(path.read_text(encoding="utf-8"))
    assert parsed["experimental_feature"] == {"active": True}
    assert load_settings(path, env={}).memory_enabled is False


# ---------------------------------------------------------------------------
# 2. Corrupt, truncated, duplicate-key, binary, non-UTF-8, and BOM files
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("label", "payload"),
    [
        ("duplicate_key", b"[memory]\nenabled = true\nenabled = false\n"),
        (
            "duplicate_table",
            b"[memory]\nenabled = false\n\n[memory]\nshare_with_cloud = false\n",
        ),
        ("inline_table_conflict", b"memory = { enabled = false }\n"),
        ("dotted_key_conflict", b"memory.enabled = false\n"),
        ("truncated_header", b"[memory\nenabled = false"),
        ("unclosed_string", b'[local]\nmodel = "unterminated\n'),
        ("utf8_bom", "\ufeff[memory]\nenabled = false\n".encode()),
        ("deep_nesting", b"a = " + b"[" * 600 + b"]" * 600 + b"\n"),
        ("binary_nul", b"\x00\x01\x02[memory]\nenabled = false\n"),
        ("invalid_utf8", b"\xff\xfe\xfd\x80[memory]\nenabled = false\n"),
    ],
)
def test_set_flag_preserves_file_byte_for_byte_on_corrupt_or_duplicate_toml(
    tmp_path: Path, label: str, payload: bytes
):
    folder = tmp_path / label
    path = _write_bytes(folder / "config.toml", payload)
    with pytest.raises(ConfigError):
        set_flag("memory", "enabled", True, path)
    assert path.read_bytes() == payload
    assert _temp_files(folder) == []


@pytest.mark.parametrize(
    ("label", "payload"),
    [
        ("duplicate_key", b"[local]\ntimeout = 10\ntimeout = 20\n"),
        ("duplicate_table", b"[router]\nmode = 'auto'\n[router]\nmask_cloud = true\n"),
        ("truncated_toml", b'[local]\nurl = "http://127.0.0.1:8080/v1'),
        ("binary_nul", b"\x00\x00\x00\x00"),
        ("invalid_utf8", b"\x80\x81\xfe\xff"),
    ],
)
def test_load_settings_rejects_duplicate_keys_headers_binary_and_non_utf8(
    tmp_path: Path, label: str, payload: bytes
):
    path = _write_bytes(tmp_path / label / "config.toml", payload)
    with pytest.raises(ConfigError, match=r"config\.toml"):
        load_settings(path, env={})


# ---------------------------------------------------------------------------
# 3. Symlink, FIFO, directory, read-only, atomic write, and 0o600 permissions
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("umask", [0o000, 0o022, 0o077])
def test_set_flag_creates_file_with_private_mode_0600_regardless_of_umask(
    tmp_path: Path, umask: int
):
    path = tmp_path / f"u{umask:o}" / "config.toml"
    old_umask = os.umask(umask)
    try:
        set_flag("memory", "enabled", True, path)
    finally:
        os.umask(old_umask)
    mode = stat.S_IMODE(os.lstat(path).st_mode)
    assert mode == 0o600


def test_set_flag_in_read_only_directory_raises_config_error_and_leaves_no_temp_files(
    tmp_path: Path,
):
    if os.geteuid() == 0:
        pytest.skip("root bypasses POSIX directory mode bits")
    folder = tmp_path / "readonly"
    path = _write_text(folder / "config.toml", "[memory]\nenabled = false\n")
    folder.chmod(0o500)
    try:
        with pytest.raises(ConfigError, match="cannot write"):
            set_flag("memory", "enabled", True, path)
        assert path.read_text(encoding="utf-8") == "[memory]\nenabled = false\n"
        assert _temp_files(folder) == []
    finally:
        folder.chmod(0o700)


def test_set_flag_refuses_directory_in_place_of_config_and_leaves_no_temp_files(tmp_path: Path):
    folder = tmp_path / "gloxi"
    folder.mkdir()
    target = folder / "config.toml"
    target.mkdir()
    with pytest.raises(ConfigError):
        set_flag("memory", "enabled", True, target)
    assert target.is_dir()
    assert _temp_files(folder) == []


def test_load_settings_on_fifo_returns_defaults_without_blocking(tmp_path: Path):
    fifo = tmp_path / "config.toml"
    os.mkfifo(fifo)
    start = time.monotonic()
    settings = load_settings(fifo, env={})
    assert time.monotonic() - start < 2.0
    assert settings == load_settings(tmp_path / "missing.toml", env={})


@pytest.mark.xfail(
    strict=True,
    reason="Bug E1: set_flag follows symlinks via is_file()/read_text() and replaces the symlink",
)
def test_set_flag_refuses_symlink_to_regular_file(tmp_path: Path):
    victim = _write_text(tmp_path / "victim.toml", '[cloud]\napi_key = "invented-secret-value"\n')
    link = tmp_path / "config.toml"
    link.symlink_to(victim)

    with pytest.raises(ConfigError):
        set_flag("memory", "enabled", True, link)

    assert link.is_symlink()
    assert victim.read_text(encoding="utf-8") == '[cloud]\napi_key = "invented-secret-value"\n'


@pytest.mark.xfail(
    strict=True,
    reason="Bug E1: set_flag treats a dangling symlink as absent and overwrites it",
)
def test_set_flag_refuses_dangling_symlink(tmp_path: Path):
    target = tmp_path / "never-created.toml"
    link = tmp_path / "config.toml"
    link.symlink_to(target)

    with pytest.raises(ConfigError):
        set_flag("memory", "enabled", True, link)

    assert link.is_symlink()
    assert not target.exists()


@pytest.mark.xfail(
    strict=True,
    reason="Bug E1: set_flag replaces a symlink pointing to a directory instead of refusing it",
)
def test_set_flag_refuses_symlink_to_directory(tmp_path: Path):
    real_dir = tmp_path / "real_dir"
    real_dir.mkdir()
    link = tmp_path / "config.toml"
    link.symlink_to(real_dir)

    with pytest.raises(ConfigError):
        set_flag("memory", "enabled", True, link)

    assert link.is_symlink()


@pytest.mark.xfail(
    strict=True,
    reason="Bug E2: set_flag treats a FIFO as absent and silently replaces it with a regular file",
)
def test_set_flag_refuses_fifo_without_replacing_it(tmp_path: Path):
    fifo = tmp_path / "config.toml"
    os.mkfifo(fifo)

    with pytest.raises(ConfigError):
        set_flag("memory", "enabled", True, fifo)

    assert stat.S_ISFIFO(os.lstat(fifo).st_mode)


# ---------------------------------------------------------------------------
# 4. TOML injection, invalid types, and parser-structure attacks on config_edit
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("table", "key"),
    [
        ("[memory]", "enabled"),
        ("../router", "enabled"),
        ("", "enabled"),
        ("memory\x00evil", "enabled"),
        ("memory\u202eevil", "enabled"),
        ("router", "../enabled"),
        ("router", ""),
        ("router", "enabled\x00x"),
        ("router", "enabled\u202ex"),
    ],
)
def test_set_flag_rejects_syntactically_invalid_table_and_key_names(
    tmp_path: Path, table: str, key: str
):
    path = _write_text(tmp_path / "config.toml", "[memory]\nenabled = false\n")
    before = path.read_bytes()
    with pytest.raises(ConfigError):
        set_flag(table, key, True, path)
    assert path.read_bytes() == before


@pytest.mark.xfail(
    strict=True,
    reason="Bug E3: set_flag does not validate table names (valid-TOML/BiDi injection)",
)
@pytest.mark.parametrize(
    "bad_table",
    [
        "custom]\n[router]\ncloud_allowed = true\n[extra",
        "custom] # injected comment\n[extra",
        '"evil\u202e"',
    ],
)
def test_set_flag_rejects_toml_injecting_table_names(tmp_path: Path, bad_table: str):
    path = _write_text(tmp_path / "config.toml", '[local]\nmodel = "demo"\n')
    before = path.read_bytes()
    with pytest.raises(ConfigError):
        set_flag(bad_table, "enabled", True, path)
    assert path.read_bytes() == before


@pytest.mark.xfail(
    strict=True,
    reason="Bug E4: set_flag does not validate key names and allows valid-TOML key/BiDi injection",
)
@pytest.mark.parametrize(
    "bad_key",
    [
        "enabled = false\ncloud_allowed",
        "enabled = true #",
        "injected = 1\nreal_key",
        '"evil\u202e"',
    ],
)
def test_set_flag_rejects_toml_injecting_key_names(tmp_path: Path, bad_key: str):
    path = _write_text(tmp_path / "config.toml", "[router]\nmask_cloud = true\n")
    before = path.read_bytes()
    with pytest.raises(ConfigError):
        set_flag("router", bad_key, True, path)
    assert path.read_bytes() == before


@pytest.mark.xfail(
    strict=True,
    reason="Bug E5: set_flag coerces non-bool values via truthiness ('false' writes true)",
)
@pytest.mark.parametrize("bad_value", ["false", "true", 0, 1, None])
def test_set_flag_rejects_non_bool_value(tmp_path: Path, bad_value: object):
    path = _write_text(tmp_path / "config.toml", "[memory]\nenabled = false\n")
    before = path.read_bytes()
    with pytest.raises((ConfigError, TypeError)):
        set_flag("memory", "enabled", bad_value, path)  # type: ignore[arg-type]
    assert path.read_bytes() == before


@pytest.mark.xfail(
    strict=True,
    reason="Bug E6: _edit matches fake [table] headers inside multiline triple-quoted strings",
)
def test_set_flag_does_not_corrupt_multiline_string_containing_fake_header(tmp_path: Path):
    original = 'system_prompt = """\n[memory]\nenabled = false\n"""\n'
    path = _write_text(tmp_path / "config.toml", original)
    set_flag("memory", "enabled", True, path)

    parsed = tomllib.loads(path.read_text(encoding="utf-8"))
    assert parsed["system_prompt"] == "[memory]\nenabled = false\n"
    assert parsed["memory"]["enabled"] is True


@pytest.mark.xfail(
    strict=True,
    reason="Bug E7: _HEADER ignores [[array_of_tables]], so edits bleed into [[items]]",
)
def test_set_flag_does_not_bleed_into_array_of_tables(tmp_path: Path):
    original = "[memory]\nshare_with_cloud = false\n\n[[items]]\nenabled = false\n"
    path = _write_text(tmp_path / "config.toml", original)
    set_flag("memory", "enabled", True, path)

    parsed = tomllib.loads(path.read_text(encoding="utf-8"))
    assert parsed["memory"] == {"share_with_cloud": False, "enabled": True}
    assert parsed["items"] == [{"enabled": False}]


@pytest.mark.xfail(
    strict=True,
    reason="Bug E8: key_line regex [^#\\s]+ breaks on quoted values with spaces",
)
def test_set_flag_replaces_quoted_value_with_spaces_preserving_comment(tmp_path: Path):
    original = '[memory]\nenabled = "yes please"  # keep this comment\n'
    path = _write_text(tmp_path / "config.toml", original)
    set_flag("memory", "enabled", False, path)

    updated = path.read_text(encoding="utf-8")
    assert "# keep this comment" in updated
    assert tomllib.loads(updated)["memory"]["enabled"] is False


# ---------------------------------------------------------------------------
# 5. Concurrent writes & temp-file isolation
# ---------------------------------------------------------------------------


def test_concurrent_writes_to_same_key_never_corrupt_or_leave_temp_files(tmp_path: Path):
    folder = tmp_path / "concurrent"
    path = _write_text(folder / "config.toml", "[memory]\nenabled = false\n")
    barrier = threading.Barrier(8)
    errors: list[BaseException] = []

    def worker(idx: int) -> None:
        try:
            barrier.wait(timeout=5)
            for step in range(10):
                set_flag("memory", "enabled", (idx + step) % 2 == 0, path)
                parsed = tomllib.loads(path.read_text(encoding="utf-8"))
                assert isinstance(parsed["memory"]["enabled"], bool)
        except BaseException as exc:  # pragma: no cover - captured for assertion
            errors.append(exc)

    threads = [threading.Thread(target=worker, args=(i,)) for i in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=15)

    assert errors == []
    assert _temp_files(folder) == []
    assert isinstance(load_settings(path, env={}).memory_enabled, bool)


@pytest.mark.xfail(
    strict=True,
    reason="Bug E9: set_flag lacks file locking around read-modify-write, causing lost updates",
)
def test_concurrent_writes_to_distinct_keys_do_not_lose_updates(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    path = _write_text(tmp_path / "config.toml", "[custom]\nbase = true\n")
    real_edit = config_edit._edit

    def slow_edit(text: str, table: str, key: str, value: bool) -> str:
        time.sleep(0.02)
        return real_edit(text, table, key, value)

    monkeypatch.setattr(config_edit, "_edit", slow_edit)

    keys = [f"flag_{i}" for i in range(8)]
    barrier = threading.Barrier(len(keys))
    errors: list[BaseException] = []

    def worker(key: str) -> None:
        try:
            barrier.wait(timeout=5)
            set_flag("custom", key, True, path)
        except BaseException as exc:  # pragma: no cover - captured for assertion
            errors.append(exc)

    threads = [threading.Thread(target=worker, args=(k,)) for k in keys]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=15)

    assert errors == []
    parsed = tomllib.loads(path.read_text(encoding="utf-8"))
    for key in keys:
        assert parsed["custom"].get(key) is True, f"lost update for {key}"


# ---------------------------------------------------------------------------
# 6. Env var precedence, empty-env isolation, and type coercion edge cases
# ---------------------------------------------------------------------------


def test_empty_env_dict_is_isolated_from_process_environ(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    monkeypatch.setenv("GLOXI_LOCAL_MODEL", "leaked-from-process-env")
    monkeypatch.setenv("GLOXI_MEMORY", "0")
    monkeypatch.setenv("GLOXI_APPS", "1")
    monkeypatch.setenv("GLOXI_APPS_PORT", "9999")
    monkeypatch.setenv("GLOXI_CLOUD_ALLOWED", "1")

    settings = load_settings(tmp_path / "absent.toml", env={})
    assert settings.local.model == "local"
    assert settings.memory_enabled is True
    assert settings.apps_enabled is False
    assert settings.apps_port == DEFAULT_APPS_PORT
    assert settings.router.cloud_allowed is False


def test_env_overrides_edited_file_while_empty_env_reads_edited_file(tmp_path: Path):
    path = tmp_path / "config.toml"
    set_flag("memory", "enabled", False, path)
    set_flag("memory", "share_with_cloud", True, path)
    set_flag("apps", "enabled", True, path)

    from_file = load_settings(path, env={})
    assert from_file.memory_enabled is False
    assert from_file.memory_share_with_cloud is True
    assert from_file.apps_enabled is True

    from_env = load_settings(
        path,
        env={
            "GLOXI_MEMORY": "true",
            "GLOXI_MEMORY_CLOUD": "false",
            "GLOXI_APPS": "0",
            "GLOXI_APPS_PORT": "9001",
            "GLOXI_WEATHER_DAILY_LIMIT": "42",
        },
    )
    assert from_env.memory_enabled is True
    assert from_env.memory_share_with_cloud is False
    assert from_env.apps_enabled is False
    assert from_env.apps_port == 9001
    assert from_env.weather_daily_limit == 42


@pytest.mark.parametrize("port", [1024, 65535])
def test_apps_port_accepts_boundary_values(tmp_path: Path, port: int):
    path = _write_text(tmp_path / "config.toml", f"[apps]\nport = {port}\n")
    assert load_settings(path, env={}).apps_port == port


@pytest.mark.parametrize(
    "raw",
    ["1023", "65536", "0", "-1", "true", "false", '"abc"', "[]", "nan"],
)
def test_apps_port_rejects_invalid_values(tmp_path: Path, raw: str):
    path = _write_text(tmp_path / "config.toml", f"[apps]\nport = {raw}\n")
    with pytest.raises(ConfigError, match="port"):
        load_settings(path, env={})


@pytest.mark.xfail(
    strict=True,
    reason="Bug C1: _port raises uncaught OverflowError on inf/-inf instead of ConfigError",
)
@pytest.mark.parametrize("raw", ["inf", "-inf"])
def test_apps_port_rejects_infinity_as_config_error(tmp_path: Path, raw: str):
    path = _write_text(tmp_path / "config.toml", f"[apps]\nport = {raw}\n")
    with pytest.raises(ConfigError, match="port"):
        load_settings(path, env={})


@pytest.mark.xfail(
    strict=True,
    reason="Bug C2: _port silently truncates non-integer float 8866.9 to 8866",
)
def test_apps_port_rejects_non_integer_float(tmp_path: Path):
    path = _write_text(tmp_path / "config.toml", "[apps]\nport = 8866.9\n")
    with pytest.raises(ConfigError, match="port"):
        load_settings(path, env={})


@pytest.mark.parametrize("limit", [0, 1_000_000])
def test_weather_daily_limit_accepts_boundary_values(tmp_path: Path, limit: int):
    path = _write_text(tmp_path / "config.toml", f"[weather]\ndaily_limit = {limit}\n")
    assert load_settings(path, env={}).weather_daily_limit == limit


@pytest.mark.parametrize(
    "raw",
    ["-1", "1000001", "1.5", "true", "false", "nan", "inf", "-inf", '"many"'],
)
def test_weather_daily_limit_rejects_invalid_values(tmp_path: Path, raw: str):
    path = _write_text(tmp_path / "config.toml", f"[weather]\ndaily_limit = {raw}\n")
    with pytest.raises(ConfigError, match="daily_limit"):
        load_settings(path, env={})


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("", ""),
        ("http://127.0.0.1:8081/v1/", "http://127.0.0.1:8081/v1"),
        ("http://localhost:8081///", "http://localhost:8081"),
        ("http://[::1]:8081/v1", "http://[::1]:8081/v1"),
    ],
)
def test_apps_fim_url_accepts_loopback_and_strips_slashes(tmp_path: Path, raw: str, expected: str):
    path = _write_text(tmp_path / "config.toml", f'[apps]\nfim_url = "{raw}"\n')
    assert load_settings(path, env={}).apps_fim_url == expected


@pytest.mark.parametrize("raw", ["https://remote.example/v1", "http://192.0.2.10:8081/v1"])
def test_apps_fim_url_rejects_remote_hosts(tmp_path: Path, raw: str):
    path = _write_text(tmp_path / "config.toml", f'[apps]\nfim_url = "{raw}"\n')
    with pytest.raises(ConfigError, match="fim_url"):
        load_settings(path, env={})


@pytest.mark.xfail(
    strict=True,
    reason="Bug C3: _fim_url crashes with uncaught ValueError on malformed IPv6 URL",
)
def test_apps_fim_url_rejects_malformed_ipv6_as_config_error(tmp_path: Path):
    path = _write_text(tmp_path / "config.toml", '[apps]\nfim_url = "http://[::1"\n')
    with pytest.raises(ConfigError, match="fim_url"):
        load_settings(path, env={})


@pytest.mark.xfail(
    strict=True,
    reason="Bug C4: _fim_url accepts non-http(s) schemes like file:// or ftp:// on localhost",
)
@pytest.mark.parametrize("raw", ["file://localhost/etc/passwd", "ftp://127.0.0.1:8080/v1"])
def test_apps_fim_url_rejects_non_http_schemes_on_loopback(tmp_path: Path, raw: str):
    path = _write_text(tmp_path / "config.toml", f'[apps]\nfim_url = "{raw}"\n')
    with pytest.raises(ConfigError, match="fim_url"):
        load_settings(path, env={})


@pytest.mark.xfail(
    strict=True,
    reason="Bug C5: _penalty accepts booleans and -inf as None instead of raising ConfigError",
)
@pytest.mark.parametrize("raw", ["true", "false", "-inf"])
def test_repeat_penalty_rejects_booleans_and_negative_infinity(tmp_path: Path, raw: str):
    path = _write_text(tmp_path / "config.toml", f"[local]\nrepeat_penalty = {raw}\n")
    with pytest.raises(ConfigError, match="repeat_penalty"):
        load_settings(path, env={})


@pytest.mark.xfail(
    strict=True,
    reason="Bug C6: _characters silently truncates non-integer float 1500.7 to 1500",
)
def test_long_message_chars_rejects_non_integer_float(tmp_path: Path):
    path = _write_text(tmp_path / "config.toml", "[router]\nlong_message_chars = 1500.7\n")
    with pytest.raises(ConfigError, match="long_message_chars"):
        load_settings(path, env={})


@pytest.mark.xfail(
    strict=True,
    reason="Bug C7: falsy non-string system_prompt silently falls back to default",
)
@pytest.mark.parametrize("raw", ["false", "0", "[]", "{}"])
def test_system_prompt_rejects_falsy_non_string_values(tmp_path: Path, raw: str):
    path = _write_text(tmp_path / "config.toml", f"system_prompt = {raw}\n")
    with pytest.raises(ConfigError, match="system_prompt"):
        load_settings(path, env={})


# ---------------------------------------------------------------------------
# 7. Offline self-check
# ---------------------------------------------------------------------------


def test_suite_has_no_network_imports():
    tree = ast.parse(Path(__file__).read_text(encoding="utf-8"))
    imported: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imported.update(alias.name.split(".")[0] for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            imported.add(node.module.split(".")[0])
    assert imported.isdisjoint(_NETWORK_MODULES)
