# SPDX-License-Identifier: GPL-3.0-or-later
"""Switch for live data from the internet: never, or ask once per session (D145).

``[network] live_data`` is ``never`` or ``ask``. The environment variable
``GLOXI_NETWORK_LIVE`` overrides the configuration file. The built-in
default is ``never``: the new "ask once per session" path stays off until
it is set to ``ask``, so a merge does not change the chat on a clean main.

When the mode is ``never``, functions that would fetch weather, news or
search results are not offered to the model. The fixed "no data" answer
is then "No data — network access is disabled." — but only when such a
function was actually withheld. If none was there to offer, the usual
honest words in ``gloxi.live_data`` stay as they are.

This module does not open the network and does not ask for permission.
Asking once per session is a later step (the session-permission model).
"""

from __future__ import annotations

import contextlib
import os
import re
import tempfile
from collections.abc import Callable, Mapping, Sequence
from gettext import gettext as _
from pathlib import Path

from gloxi.i18n import N_, translate_to

MODES = ("never", "ask")
DEFAULT = "never"
ENV_NAME = "GLOXI_NETWORK_LIVE"
# English key: the interface language is applied with gettext.
DISABLED_SAYS = N_("No data — network access is disabled.")

# Names of functions that fetch live data from the internet (D124, D132, D138
# and the kinds already recognised in gloxi.live_data).
_LIVE_PARTS = ("weather", "news", "web_search", "currency", "exchange_rate")
_RATE_TOKEN = re.compile(r"(?:^|_)rate(?:_|$)")

# A [network] table heading, not [network.something] or a heading that only
# contains the word.
_NETWORK_HEAD = re.compile(r"^\s*\[network\]\s*(?:#.*)?$", re.IGNORECASE)
_OTHER_HEAD = re.compile(r"^\s*\[")
# live_data = "ask" (optional comment). Not chat.live_data and not a dotted key.
_LIVE_LINE = re.compile(r"^(\s*live_data\s*=\s*)(?:\"[^\"]*\"|'[^']*'|[^#\n]+?)(\s*(?:#.*)?)?$")
MAX_CONFIG = 1_048_576


class NetworkLiveError(Exception):
    """The mode is missing, unknown, or the configuration file cannot be used."""


def parse_mode(value: object, *, default: str | None = None) -> str:
    """Return ``never`` or ``ask``.

    ``None`` or ``""`` yield ``default`` when one is given; otherwise they
    are an error, like any other unknown value.
    """
    if value is None or value == "":
        if default is None:
            raise NetworkLiveError("network live_data must be one of never, ask, got ''")
        return default
    if not isinstance(value, str) or value not in MODES:
        raise NetworkLiveError(
            f"network live_data must be one of {', '.join(MODES)}, got {value!r}"
        )
    return value


def mode_from(
    env: Mapping[str, str] | None = None,
    table: Mapping[str, object] | None = None,
    default: str = DEFAULT,
) -> tuple[str, str]:
    """The effective mode and where it came from: ``env``, ``file`` or ``default``.

    The environment wins when ``GLOXI_NETWORK_LIVE`` is set and not empty.
    An unknown value is an error, including in the environment.
    """
    env = {} if env is None else env
    raw = env.get(ENV_NAME)
    if raw:
        return parse_mode(raw), "env"
    table = {} if table is None else table
    if table.get("live_data") not in (None, ""):
        return parse_mode(table.get("live_data")), "file"
    return default, "default"


def hides_live_tools(mode: str) -> bool:
    """True when live-data functions must not be offered to the model."""
    return mode == "never"


def is_live_tool(name: str) -> bool:
    """True when ``name`` is a weather, news, search or rates function."""
    low = name.lower()
    return any(part in low for part in _LIVE_PARTS) or bool(_RATE_TOKEN.search(low))


def partition_definitions(
    definitions: Sequence[Mapping[str, object]], mode: str
) -> tuple[list[dict], list[dict]]:
    """Split tool definitions into (visible, hidden) for ``mode``.

    In ``ask`` (and any other mode than ``never``) nothing is hidden.
    """
    visible: list[dict] = []
    hidden: list[dict] = []
    for item in definitions:
        as_dict = dict(item)
        name = _definition_name(as_dict)
        if hides_live_tools(mode) and name and is_live_tool(name):
            hidden.append(as_dict)
        else:
            visible.append(as_dict)
    return visible, hidden


def definition_names(definitions: Sequence[Mapping[str, object]]) -> list[str]:
    """Function names from OpenAI-style tool definitions, skipping broken entries."""
    names: list[str] = []
    for item in definitions:
        name = _definition_name(item)
        if name:
            names.append(name)
    return names


def should_say_disabled(
    mode: str, wanted: str | None, offered_names: Sequence[str], hidden_names: Sequence[str]
) -> bool:
    """True when the refusal should be the 'network access is disabled' text.

    Only when the mode is ``never`` and a function that could have answered
    ``wanted`` was withheld. Otherwise the usual words in ``live_data.says``
    stay (no behaviour change on a clean main, where no such function exists).
    """
    if not hides_live_tools(mode) or not wanted:
        return False
    if any(_covers(wanted, name) for name in offered_names):
        return False
    return any(_covers(wanted, name) for name in hidden_names)


def disabled_says(lang: str | None = None) -> str:
    """The fixed refusal, in ``lang`` (the question's language) or else the interface language."""
    return translate_to(DISABLED_SAYS, lang) if lang else _(DISABLED_SAYS)


def settings_text(mode: str, source: str = "default", *, env_overrides: bool = False) -> str:
    """People-facing text for ``/settings``: the mode, where it came from, how to change it."""
    parse_mode(mode)
    if mode == "never":
        meaning = _("Off. Gloxi will not use the internet for weather, news or search.")
    else:
        meaning = _("Ask once per session before using the internet for weather, news or search.")
    current = _("Current mode: {mode}.").format(mode=mode)
    if source == "env":
        origin = _("This comes from the GLOXI_NETWORK_LIVE environment variable.")
    elif source == "file":
        origin = _("This comes from the Gloxi configuration file.")
    else:
        origin = _("This is the default.")
    how = _(
        "Type /settings never or /settings ask to change this. "
        "You can also ask Gloxi, or set [network] live_data in the configuration file."
    )
    parts = [current, meaning, origin, how]
    if env_overrides or source == "env":
        parts.append(
            _(
                "The environment variable GLOXI_NETWORK_LIVE still decides the "
                "effective mode until it is unset."
            )
        )
    return "\n".join(parts)


def settings_command(
    text: str,
    *,
    mode: str,
    source: str = "default",
    set_mode: Callable[[str], None] | None = None,
    env_overrides: bool = False,
) -> str | None:
    """If ``text`` is a ``/settings`` command, return the reply; otherwise None.

    ``/settings`` shows the mode. ``/settings never`` and ``/settings ask``
    change it through ``set_mode`` (the person's own command, not a model
    call). An unknown word is refused and nothing is written. When the
    environment variable is set, a change still writes the file but the
    reply says the variable still wins.
    """
    stripped = text.strip()
    if stripped != "/settings" and not stripped.startswith("/settings "):
        return None
    rest = stripped[len("/settings") :].strip()
    if not rest:
        return settings_text(mode, source, env_overrides=env_overrides or source == "env")
    if rest not in MODES:
        return _("Unknown mode {value}. Use /settings never or /settings ask.").format(
            value=repr(rest)
        )
    if set_mode is None:
        return _("This copy of Gloxi cannot change the setting.")
    set_mode(rest)
    new_source = "file"
    shown = rest
    overrides = env_overrides or source == "env"
    if overrides:
        # The file changed, but the effective mode is still the environment.
        shown = mode
        new_source = "env"
    return settings_text(shown, new_source, env_overrides=overrides)


def read_file_mode(path: Path, default: str = DEFAULT) -> tuple[str, str]:
    """Read ``[network] live_data`` from ``path``. Missing file → the default."""
    try:
        if not path.is_file():
            return default, "default"
        data = _load_toml(path)
    except OSError as exc:
        raise NetworkLiveError(f"cannot read {path}: {exc}") from exc
    network = data.get("network", {})
    if not isinstance(network, dict):
        raise NetworkLiveError(f"{path}: [network] must be a table")
    if network.get("live_data") in (None, ""):
        return default, "default"
    return parse_mode(network.get("live_data")), "file"


def write_file_mode(path: Path, mode: str) -> None:
    """Set ``[network] live_data`` in ``path``, keeping the rest of the file."""
    mode = parse_mode(mode)
    try:
        if path.exists() and not path.is_file():
            raise NetworkLiveError(f"cannot write {path}: not a file")
        if path.is_file():
            text = _read_limited(path)
            _load_toml_text(text, path)  # refuse to edit a broken file
            updated = _edit_network_live(text, mode)
        else:
            updated = f'[network]\nlive_data = "{mode}"\n'
            path.parent.mkdir(parents=True, exist_ok=True)
        _atomic_write(path, updated)
    except NetworkLiveError:
        raise
    except OSError as exc:
        raise NetworkLiveError(f"cannot write {path}: {exc}") from exc


def _definition_name(item: Mapping[str, object]) -> str:
    function = item.get("function")
    if not isinstance(function, Mapping):
        return ""
    name = function.get("name")
    return name if isinstance(name, str) else ""


def _covers(wanted: str, name: str) -> bool:
    """Whether a function name could answer this kind of live-data question."""
    low = name.lower()
    if wanted == "weather":
        return "weather" in low
    if wanted == "news":
        return "news" in low
    if wanted == "rates":
        return "currency" in low or "exchange_rate" in low or bool(_RATE_TOKEN.search(low))
    return False


def _load_toml(path: Path) -> dict:
    return _load_toml_text(_read_limited(path), path)


def _read_limited(path: Path) -> str:
    size = path.stat().st_size
    if size > MAX_CONFIG:
        raise NetworkLiveError(f"{path} is too large to be a configuration file")
    return path.read_text(encoding="utf-8")


def _load_toml_text(text: str, path: Path) -> dict:
    import tomllib

    try:
        data = tomllib.loads(text)
    except (ValueError, RecursionError) as exc:
        raise NetworkLiveError(f"cannot read {path}: {exc}") from exc
    if not isinstance(data, dict):
        raise NetworkLiveError(f"{path}: configuration must be a table")
    return data


def _edit_network_live(text: str, mode: str) -> str:
    """Replace or add ``live_data`` under ``[network]``, leaving other sections alone."""
    lines = text.splitlines(keepends=True)
    start = None
    for i, line in enumerate(lines):
        if _NETWORK_HEAD.match(line.rstrip("\r\n")):
            start = i
            break
    if start is None:
        addition = f'[network]\nlive_data = "{mode}"\n'
        if text and not text.endswith(("\n", "\r")):
            return text + "\n" + addition
        return text + addition
    end = len(lines)
    for j in range(start + 1, len(lines)):
        if _OTHER_HEAD.match(lines[j]):
            end = j
            break
    for k in range(start + 1, end):
        match = _LIVE_LINE.match(lines[k].rstrip("\r\n"))
        if match:
            newline = "\n" if lines[k].endswith("\n") else ""
            if lines[k].endswith("\r\n"):
                newline = "\r\n"
            comment = match.group(2) or ""
            lines[k] = f'{match.group(1)}"{mode}"{comment}{newline}'
            return "".join(lines)
    insert = f'live_data = "{mode}"\n'
    # Keep a following section separated by a blank line if there was one.
    lines.insert(start + 1, insert)
    return "".join(lines)


def _atomic_write(path: Path, text: str) -> None:
    directory = path.parent
    fd, tmp = tempfile.mkstemp(prefix=".gloxi-network-", suffix=".tmp", dir=directory)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(text)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp, path)
    except Exception:
        with contextlib.suppress(OSError):
            os.unlink(tmp)
        raise


def effective_mode(
    path: Path | None = None,
    env: Mapping[str, str] | None = None,
    default: str = DEFAULT,
) -> tuple[str, str]:
    """Mode from the environment, then the file, then the default."""
    env = os.environ if env is None else env
    raw = env.get(ENV_NAME)
    if raw:
        return parse_mode(raw), "env"
    if path is None:
        return default, "default"
    mode, source = read_file_mode(path, default=default)
    return mode, source
