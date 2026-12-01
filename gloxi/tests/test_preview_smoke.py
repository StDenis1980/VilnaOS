# SPDX-License-Identifier: GPL-3.0-or-later
"""Smoke tests for the Gloxi preview CLI, without a model and without the network.

The 15 interface languages are English plus the catalogues in ``gloxi/locale``
(ADR 0009). ``LANGUAGE`` or ``LC_ALL`` selects the language. A closed
``127.0.0.1`` port stands in for the missing model server, so nothing is
downloaded and no server is started.
"""

from __future__ import annotations

import gettext
import os
import re
import stat
import subprocess
import sys
from pathlib import Path

import pytest

import gloxi
from gloxi import __version__, ai_notice
from gloxi.cli import HELP, LLAMA_HINT, main
from gloxi.i18n import DOMAIN, LOCALE_DIR

# English (source) and the 14 shipped catalogues.
LANGUAGES = (
    "en",
    "uk",
    "es",
    "pl",
    "de",
    "fr",
    "it",
    "ro",
    "cs",
    "lt",
    "ca",
    "ca@valencia",
    "gl",
    "eu",
    "pt",
)

PASTE = "To paste into the feedback form:"
TRACEBACK = "Traceback (most recent call last)"
CANNOT_REACH = "cannot reach the model at {url}: {reason}"
CANNOT_READ = "cannot read {path}: {reason}"
NO_SERVER_HINT = (
    "No language model answers at {url}, and Gloxi cannot start one here: "
    "it will not be able to answer."
)
ROUTER_MODE = "router mode must be one of {modes}, got {value}"
# A port that refuses connections immediately. No process listens here.
CLOSED_URL = "http://127.0.0.1:1/v1"


def catalogue(lang: str, msgid: str) -> str:
    """``msgid`` as shown in ``lang`` (English is the source text)."""
    if lang == "en":
        return msgid
    return gettext.translation(DOMAIN, str(LOCALE_DIR), languages=[lang]).gettext(msgid)


def assert_said(text: str, lang: str, msgid: str) -> None:
    """Every fixed part of ``msgid`` in ``lang`` is in ``text``: shown, and translated."""
    for part in re.split(r"\{\w+\}", catalogue(lang, msgid)):
        part = part.strip(" :;()")
        if part:
            assert part in text, (lang, part)


def preview_env(tmp_path: Path, lang: str, *, via: str = "LANGUAGE") -> dict[str, str]:
    """A home of its own, no config file, no model, tools off, no model server."""
    home = tmp_path / "home"
    config = tmp_path / "config"
    data = tmp_path / "data"
    state = tmp_path / "state"
    cache = tmp_path / "cache"
    tmp = tmp_path / "tmp"
    for path in (home, config, data, state, cache, tmp):
        path.mkdir()
    env = {
        "HOME": str(home),
        "XDG_CONFIG_HOME": str(config),
        "XDG_DATA_HOME": str(data),
        "XDG_STATE_HOME": str(state),
        "XDG_CACHE_HOME": str(cache),
        "TMPDIR": str(tmp),
        "PATH": os.environ.get("PATH", ""),
        "TERM": "dumb",
        "GLOXI_TOOLS": "0",
        "GLOXI_LOCAL_URL": CLOSED_URL,
        "GLOXI_START_SERVER": "0",
        "PYTHONNOUSERSITE": "1",
        # The gloxi this test imported, also where it is not installed (the RPM %check).
        "PYTHONPATH": str(Path(gloxi.__file__).resolve().parent.parent),
    }
    if via == "LANGUAGE":
        env["LANGUAGE"] = lang
        env["LC_ALL"] = "C.UTF-8"
        env["LANG"] = "C.UTF-8"
    elif via == "LC_ALL":
        env["LC_ALL"] = lang
        env["LANG"] = lang
    else:
        raise ValueError(f"unknown locale source: {via}")
    if lib := os.environ.get("LD_LIBRARY_PATH"):
        env["LD_LIBRARY_PATH"] = lib
    return env


def run_module(
    args: list[str],
    env: dict[str, str],
    *,
    stdin: str | None = None,
    timeout: float = 20,
) -> subprocess.CompletedProcess[str]:
    """Run ``python -m gloxi`` (the ``__main__.py`` entry)."""
    return subprocess.run(
        [sys.executable, "-m", "gloxi", *args],
        env=env,
        input=stdin,
        capture_output=True,
        text=True,
        timeout=timeout,
        check=False,
    )


def output(proc: subprocess.CompletedProcess[str]) -> str:
    return (proc.stdout or "") + (proc.stderr or "")


def assert_no_traceback(proc: subprocess.CompletedProcess[str]) -> None:
    text = output(proc)
    assert TRACEBACK not in text, text
    # An unexpected exception name on its own line is a Python crash, not a
    # "Permission denied" inside a ``gloxi:`` message.
    for name in ("PermissionError", "OSError", "FileNotFoundError", "KeyError"):
        assert f"\n{name}:" not in text, text


def write_config(env: dict[str, str], text: str) -> Path:
    path = Path(env["XDG_CONFIG_HOME"]) / "gloxi" / "config.toml"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


def isolate_process_env(monkeypatch: pytest.MonkeyPatch, env: dict[str, str]) -> None:
    """Point ``main()`` at the same isolated home as the subprocess tests."""
    for key in (
        "LANGUAGE",
        "LC_ALL",
        "LANG",
        "LC_MESSAGES",
        "GLOXI_LOCAL_URL",
        "GLOXI_START_SERVER",
        "GLOXI_TOOLS",
        "GLOXI_CLOUD_URL",
        "GLOXI_CLOUD_API_KEY",
        "GLOXI_CLOUD_ALLOWED",
        "GLOXI_ROUTER_MODE",
    ):
        monkeypatch.delenv(key, raising=False)
    for key, value in env.items():
        monkeypatch.setenv(key, value)


@pytest.mark.parametrize("via", ("LANGUAGE", "LC_ALL"))
@pytest.mark.parametrize("lang", LANGUAGES)
def test_version_prints_the_package_version(tmp_path: Path, lang: str, via: str) -> None:
    proc = run_module(["--version"], preview_env(tmp_path, lang, via=via))
    assert proc.returncode == 0
    assert_no_traceback(proc)
    assert proc.stdout.strip() == f"gloxi {__version__}"
    assert proc.stderr == ""


@pytest.mark.parametrize("via", ("LANGUAGE", "LC_ALL"))
@pytest.mark.parametrize("lang", LANGUAGES)
def test_help_explains_the_commands(tmp_path: Path, lang: str, via: str) -> None:
    proc = run_module(["--help"], preview_env(tmp_path, lang, via=via))
    assert proc.returncode == 0
    assert_no_traceback(proc)
    assert "usage:" in proc.stdout
    assert "--version" in proc.stdout
    for command in ("chat", "ask", "check"):
        assert command in proc.stdout


@pytest.mark.parametrize("via", ("LANGUAGE", "LC_ALL"))
@pytest.mark.parametrize("lang", LANGUAGES)
def test_check_reports_in_the_interface_language(tmp_path: Path, lang: str, via: str) -> None:
    proc = run_module(["check"], preview_env(tmp_path, lang, via=via))
    assert proc.returncode == 0
    assert_no_traceback(proc)
    heading = catalogue(lang, PASTE)
    assert heading in proc.stdout
    # A machine without a model still gets a verdict and the English facts block
    # (the block is written for a bug report, on purpose).
    assert proc.stdout.strip().splitlines()[0]
    assert "```" in proc.stdout
    assert f"Gloxi: {__version__}" in proc.stdout


@pytest.mark.parametrize("via", ("LANGUAGE", "LC_ALL"))
@pytest.mark.parametrize("lang", LANGUAGES)
def test_chat_without_a_config_starts_and_explains(tmp_path: Path, lang: str, via: str) -> None:
    env = preview_env(tmp_path, lang, via=via)
    assert not (Path(env["XDG_CONFIG_HOME"]) / "gloxi" / "config.toml").exists()
    proc = run_module(["chat"], env, stdin="")
    assert proc.returncode == 0
    assert_no_traceback(proc)
    assert f"Gloxi {__version__}." in proc.stdout
    assert catalogue(lang, HELP) in proc.stdout
    assert catalogue(lang, ai_notice.NOTICE) in proc.stdout


@pytest.mark.parametrize("via", ("LANGUAGE", "LC_ALL"))
@pytest.mark.parametrize("lang", LANGUAGES)
def test_default_command_is_chat(tmp_path: Path, lang: str, via: str) -> None:
    proc = run_module([], preview_env(tmp_path, lang, via=via), stdin="")
    assert proc.returncode == 0
    assert_no_traceback(proc)
    assert catalogue(lang, HELP) in proc.stdout


@pytest.mark.parametrize("via", ("LANGUAGE", "LC_ALL"))
@pytest.mark.parametrize("lang", LANGUAGES)
def test_chat_without_a_model_server_explains_and_stays_open(
    tmp_path: Path, lang: str, via: str
) -> None:
    proc = run_module(["chat"], preview_env(tmp_path, lang, via=via), stdin="hello\n/exit\n")
    assert proc.returncode == 0
    assert_no_traceback(proc)
    text = output(proc)
    # Said at the start, before any message is sent.
    assert_said(text, lang, NO_SERVER_HINT)
    assert_said(text, lang, CANNOT_REACH)
    assert CLOSED_URL in text
    assert catalogue(lang, LLAMA_HINT) in text


@pytest.mark.parametrize("via", ("LANGUAGE", "LC_ALL"))
@pytest.mark.parametrize("lang", LANGUAGES)
def test_ask_without_a_model_server_is_a_clear_failure(tmp_path: Path, lang: str, via: str) -> None:
    proc = run_module(["ask", "hello"], preview_env(tmp_path, lang, via=via))
    assert proc.returncode == 1
    assert_no_traceback(proc)
    text = output(proc)
    assert catalogue(lang, ai_notice.NOTICE) in text
    assert_said(text, lang, CANNOT_REACH)
    assert CLOSED_URL in text
    assert catalogue(lang, LLAMA_HINT) in text


@pytest.mark.parametrize("via", ("LANGUAGE", "LC_ALL"))
@pytest.mark.parametrize("lang", LANGUAGES)
def test_broken_config_is_a_message_and_exit_2(tmp_path: Path, lang: str, via: str) -> None:
    env = preview_env(tmp_path, lang, via=via)
    path = write_config(env, "[[[ not toml")
    proc = run_module(["chat"], env, stdin="")
    assert proc.returncode == 2
    assert_no_traceback(proc)
    err = proc.stderr.strip()
    assert err.startswith("gloxi:")
    assert_said(err, lang, CANNOT_READ)
    assert str(path) in err


@pytest.mark.parametrize("via", ("LANGUAGE", "LC_ALL"))
@pytest.mark.parametrize("lang", LANGUAGES)
def test_invalid_router_mode_is_a_message_and_exit_2(tmp_path: Path, lang: str, via: str) -> None:
    env = preview_env(tmp_path, lang, via=via)
    write_config(env, '[router]\nmode = "banana"\n')
    proc = run_module(["ask", "hello"], env)
    assert proc.returncode == 2
    assert_no_traceback(proc)
    err = proc.stderr.strip()
    assert err.startswith("gloxi:")
    assert_said(err, lang, ROUTER_MODE)
    assert "banana" in err


@pytest.mark.skipif(
    not hasattr(os, "geteuid") or os.geteuid() == 0,
    reason="root reads a file with mode 0 (the RPM %check runs as root)",
)
@pytest.mark.parametrize("via", ("LANGUAGE", "LC_ALL"))
@pytest.mark.parametrize("lang", LANGUAGES)
def test_unreadable_config_file_is_a_message_and_exit_2(
    tmp_path: Path, lang: str, via: str
) -> None:
    env = preview_env(tmp_path, lang, via=via)
    path = write_config(env, '[router]\nmode = "auto"\n')
    path.chmod(0)
    try:
        proc = run_module(["chat"], env, stdin="")
    finally:
        path.chmod(stat.S_IRUSR | stat.S_IWUSR)
    assert proc.returncode == 2
    assert_no_traceback(proc)
    err = proc.stderr.strip()
    assert err.startswith("gloxi:")
    assert_said(err, lang, CANNOT_READ)
    assert str(path) in err
    assert "Permission denied" in err


def test_main_version_and_help_and_check(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys):
    """The same paths through ``cli.main``, not only ``python -m gloxi``."""
    isolate_process_env(monkeypatch, preview_env(tmp_path, "en"))
    with pytest.raises(SystemExit) as version:
        main(["--version"])
    assert version.value.code == 0
    assert capsys.readouterr().out.strip() == f"gloxi {__version__}"

    with pytest.raises(SystemExit) as help_exit:
        main(["--help"])
    assert help_exit.value.code == 0
    assert "usage:" in capsys.readouterr().out

    assert main(["check"]) == 0
    out = capsys.readouterr().out
    assert PASTE in out
    assert TRACEBACK not in out


def test_main_broken_config_and_ask_without_server(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys
):
    env = preview_env(tmp_path, "uk", via="LANGUAGE")
    isolate_process_env(monkeypatch, env)
    write_config(env, "[[[ not toml")
    assert main(["chat"]) == 2
    err = capsys.readouterr().err
    assert err.startswith("gloxi:")
    assert_said(err, "uk", CANNOT_READ)
    assert TRACEBACK not in err

    (Path(env["XDG_CONFIG_HOME"]) / "gloxi" / "config.toml").unlink()
    assert main(["ask", "hello"]) == 1
    captured = capsys.readouterr()
    text = captured.out + captured.err
    assert TRACEBACK not in text
    assert catalogue("uk", ai_notice.NOTICE) in text
    assert catalogue("uk", LLAMA_HINT) in text
    assert_said(text, "uk", CANNOT_REACH)


def test_ask_at_a_terminal_says_it_is_an_ai_on_stdout(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys
):
    """2>/dev/null must not hide the notice from a person (Denys, 30.11.2026)."""
    env = preview_env(tmp_path, "uk", via="LANGUAGE")
    isolate_process_env(monkeypatch, env)
    monkeypatch.setattr(sys.stdout, "isatty", lambda: True)
    main(["ask", "hello"])
    assert catalogue("uk", ai_notice.NOTICE) in capsys.readouterr().out
