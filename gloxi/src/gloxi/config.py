# SPDX-License-Identifier: GPL-3.0-or-later
"""Settings for Gloxi.

Precedence, lowest to highest: built-in defaults, the TOML config file,
environment variables. The config file lives at
``$XDG_CONFIG_HOME/gloxi/config.toml`` (``~/.config/gloxi/config.toml``)::

    [local]
    url = "http://127.0.0.1:8080/v1"
    model = "local"
    timeout = 120
    start_server = true          # start the bundled llama-server if nothing answers at url
    slot = 0                     # llama-server slot that keeps the conversation cached; -1: any
    repeat_penalty = 1.1         # llama-server: penalise repeated words; 1: off

    [cloud]                      # optional: the user's own provider and key
    url = "https://api.mistral.ai/v1"
    model = "mistral-small-latest"
    # api_key = "..."            # better: GLOXI_CLOUD_API_KEY in the environment

    [router]
    mode = "auto"                # auto | local | cloud
    cloud_allowed = false        # the cloud is off until the user turns it on
    long_message_chars = 1500    # auto: longer messages go to the cloud
    mask_cloud = true            # privacy gateway: mask personal data sent to the cloud
    mask_strict = false          # also hide bare numbers that nothing ties to a person

    [tools]
    enabled = true               # files tool through Sandro, when Sandro is running
    picker = "bm25"              # bm25 (gloxi.toolpick) | stems (the earlier word-stem score)
    websearch = false            # offer mcp/websearch (D138); off until measured
    reference = false            # offer mcp/reference (offline Wikipedia); off until measured
    news = false                 # offer mcp/news (D132); off until measured
    rates = false                # offer mcp/rates (ECB and NBU exchange rates); off until checked
    open_meteo_credit = false    # show Open-Meteo (CC BY 4.0) on weather cards (D129); off
    compact = false              # shorter descriptions of program functions (gloxi.compact, D115)
    own = true                   # calculate, date_math and recipe hints (measured 18-20.12.2026)
    hardware = false             # offer mcp/hardware (hardware and network); off until measured
    reminders = false            # offer mcp/reminders (remind me at a time); off until measured
    usage_log = true             # times and functions per message, no text (gloxi usage);
                                 # on in test builds (before 1.0), local only
    action_log = false           # "what did you do" and "undo that" from Gloxi's own list; off
    morning_digest = false       # "what is on today": events, backups, health; off until measured
    schedule = false             # digest and weekly check at set times, quiet hours; off
    why_flow = false             # "why does it not work": services, health, backups; off
    scam_check = false           # "is this a scam?" about a pasted message; off
    official_letter = false      # "explain this letter": kind, IBAN, deadline, scam signs; off
    recipes = true               # fixed steps: calendar, mail, reminders, volume, ...; off = false
    freelance = false            # recipes for freelancers: letters, receipts, contracts, archive
    compound = false             # "find the file and say what is in it" run by the program
    speedtest = false            # offer mcp/speedtest (speed of the internet, with consent); off
    weather = true               # offer mcp/weather (D124); off = false

    [chat]
    help = "inline"              # inline | off: Vilna help with questions about Vilna
    language_hint = "inline"     # inline | off: remind the model of the person's language
    remember_refusals = false    # a "no" to an action holds for 3 more messages (D116)
    context_budget = false       # fit history to --ctx-size; off: last DEFAULT_MAX_TURNS
    live_data = "honest"         # honest | off: no weather, rates or news here, so say so
    web_answer = false           # check a web-search answer (D142); off until measured

    [memory]
    enabled = true               # remember what the person asks to; sealed, see "gloxi memory"
    share_with_cloud = false     # also give the facts to a cloud model (through the gateway)

    [translate]
    engine = "model"             # model | madlad: the translation model, if it was downloaded

    [network]
    live_data = "ask"            # never | ask: live data from the internet (D145)
                                 # ask (default): offer them, ask before the first use;
                                 # never: do not offer them. env: GLOXI_NETWORK_LIVE

    [language]
    langid = true                # gloxi.langid tells the person's language (D110); false: old guess

    [network]
    session_permission = true    # in "ask": ask once per session before it goes out (D144)
    [apps]                       # Gloxi for other programs: code editors (ADR 0016)
    enabled = false              # serve the local model to programs with their own key
    port = 8866                  # on 127.0.0.1 only; not 8080 (llama-server), 11434, 1234
    fim_url = ""                 # the code model's llama-server, for inline suggestions

    [weather]
    cache = false                # 15-minute forecast cache and request caps (D128)
    daily_limit = 1000           # max requests to each forecast host per UTC day
"""

from __future__ import annotations

import math
import os
import stat
import tomllib
from dataclasses import dataclass, field
from gettext import gettext as _
from pathlib import Path
from urllib.parse import urlsplit

from gloxi import localkey, usage_log

DEFAULT_LOCAL_URL = "http://127.0.0.1:8080/v1"
# Gloxi for other programs (gloxi.endpoint). Not llama-server's 8080, Ollama's
# 11434 or LM Studio's 1234, so an editor set up for one of those does not reach
# Gloxi by mistake, and Gloxi does not fail to start beside them.
DEFAULT_APPS_PORT = 8866

# No word about Ukrainian here: with one, Ministral 3 8B answered Spanish,
# Polish, German and English messages in Ukrainian (gloxi-bench 37/69, 51/69
# without it). A Ukrainian message gets its own reminder (chat.UKRAINIAN_HINT).
DEFAULT_SYSTEM_PROMPT = (
    "You are Gloxi, the assistant of Vilna OS. Answer briefly and clearly, "
    "in the language of the user's latest message. "
    "If you are not sure, say so. "
    # Tone (ADR 0043): no flattery, no claimed feelings, no hooks at goodbye.
    "If the user is mistaken, say so politely. "
    "Do not flatter them or claim feelings for them. "
    "Answer a goodbye with a short goodbye."
)


class ConfigError(Exception):
    """The config file exists but cannot be used."""


def _slot(value: object) -> int | None:
    """A llama-server slot number; a negative one lets the server choose."""
    try:
        slot = int(str(value))
    except ValueError as exc:  # also a number with 5000 digits
        raise ConfigError(
            _("slot must be a whole number, got {value}").format(value=repr(value))
        ) from exc
    return slot if slot >= 0 else None


def _penalty(value: object) -> float | None:
    """A llama-server repeat penalty: 1 or less sends none (the server's default, off)."""
    if isinstance(value, bool):
        raise ConfigError(
            _("repeat_penalty must be between 1 and 2, got {value}").format(value=repr(value))
        )
    penalty = _number(value, "repeat_penalty")
    if not math.isfinite(penalty) or penalty > 2:  # NaN, +/-inf, or too high
        raise ConfigError(
            _("repeat_penalty must be between 1 and 2, got {value}").format(value=repr(value))
        )
    return penalty if penalty > 1 else None


@dataclass(frozen=True)
class ModelEndpoint:
    """An OpenAI-compatible chat endpoint."""

    url: str
    model: str
    timeout: float = 120.0
    # The cloud key. A local server gets Gloxi's own key (gloxi.localkey).
    api_key: str | None = field(default=None, repr=False)
    # llama-server only: the slot whose cache keeps this conversation
    # (``id_slot``). Left to itself, llama-server often gave a turn an idle
    # slot without it and read the whole prompt again: up to 61 s to choose an
    # action (Build14.23). Keros asks in the last slot (sandrod keros_model).
    slot: int | None = None
    # llama-server only (``repeat_penalty``). Its default is 1, off, and on
    # long answers the 4B model looped, repeating one sentence (Build15.6).
    repeat_penalty: float | None = None
    # The longest answer of the local model, in tokens; None: until it stops.
    max_tokens: int | None = None


# About 3,000 Ukrainian characters. Without a limit an answer that looped ran
# until the window was full, 12 minutes on the reference laptop (#1063). One
# that reaches it is said to be cut off (gloxi.cut_note).
MAX_ANSWER_TOKENS = 1536


ROUTER_MODES = ("auto", "local", "cloud")
TOOLS_PICKERS = ("stems", "bm25")
# [translate] engine (gloxi.translate_madlad): the chat model, or the translation model.
TRANSLATE_ENGINES = ("model", "madlad")
# [chat] help and language_hint (gloxi.help_inject, gloxi.lang_hint).
CHAT_HELP_MODES = ("off", "inline")
CHAT_LANGUAGE_HINTS = ("off", "inline")
# [chat] live_data (gloxi.live_data): "honest" answers weather, rates and news questions
# in fixed words, because the chat has no function for them; "off" leaves it to the model.
CHAT_LIVE_DATA_MODES = ("off", "honest")
# [network] live_data (gloxi.net_live): "never" does not offer live-data tools;
# "ask" will ask once per session (that request is a later step).
NETWORK_LIVE_DATA_MODES = ("never", "ask")


@dataclass(frozen=True)
class RouterPolicy:
    mode: str = "auto"
    cloud_allowed: bool = False
    long_message_chars: int = 1500
    mask_cloud: bool = True
    mask_strict: bool = False


@dataclass(frozen=True)
class Settings:
    local: ModelEndpoint
    cloud: ModelEndpoint | None = None
    router: RouterPolicy = field(default_factory=RouterPolicy)
    system_prompt: str = DEFAULT_SYSTEM_PROMPT
    tools_enabled: bool = True
    # bm25: gloxi.toolpick, the default since it was measured with the model
    # (PR #278); stems: the earlier built-in score, kept as a fallback.
    tools_picker: str = "bm25"
    # calculate, date_math and recipe hints (D121); off until measured.
    tools_own: bool = True
    # Both on, measured with the model (5.12 and 7.12): see gloxi.chat.extras.
    chat_help: str = "inline"
    chat_language_hint: str = "inline"
    # A "no" in Sandro's window holds for a few messages (gloxi.refusals, D116); off until measured.
    chat_remember_refusals: bool = False
    chat_live_data: str = "honest"
    # ask (default): once per session, before the first use; never: not offered.
    network_live_data: str = "ask"
    # Check a web-search answer (gloxi.web_answer). Off until measured;
    # GLOXI_CHAT_WEB_ANSWER overrides.
    chat_web_answer: bool = False
    # Off until measured: gloxi.chat_budget, history from context_budget.fit.
    chat_context_budget: bool = False
    # Offer org.vilna.mcp.websearch (D138). Off until measured; GLOXI_WEBSEARCH overrides.
    tools_websearch: bool = False
    # Offer org.vilna.mcp.news (D132). Off until measured; GLOXI_NEWS overrides.
    tools_news: bool = False
    # Offer org.vilna.mcp.rates. Off until checked on a machine; GLOXI_RATES overrides.
    tools_rates: bool = False
    # Offer org.vilna.mcp.reference (offline Wikipedia and Wiktionary). Off until
    # measured; GLOXI_REFERENCE overrides.
    tools_reference: bool = False
    # Forecast cache and caps (D128). Off until the weather client is wired.
    weather_cache: bool = False
    # Conservative default for one device; a setting or the environment can lower it.
    weather_daily_limit: int = 1000
    # Show the Open-Meteo credit on a weather action card (D129). Off until measured.
    # Turn on together with the weather functions so the person sees the attribution.
    open_meteo_credit: bool = False
    # Start the bundled llama-server (engine.py) when nothing answers at local.url.
    start_server: bool = True
    # Once-per-session grant for weather, news and web search (D144); off: unused.
    network_session_permission: bool = True
    # gloxi.langid instead of the three older guesses (D110); on since 7.12.
    langid: bool = True
    # Shorter descriptions of program functions for the model (D115); off until measured.
    tools_compact: bool = False
    # Which engine text.translate uses (gloxi.translate_madlad); the chat model by default.
    translate_engine: str = "model"
    # Offer org.vilna.mcp.weather (D124). Off until measured; GLOXI_WEATHER overrides.
    tools_weather: bool = True
    # Offer org.vilna.mcp.hardware. Off until measured; GLOXI_HARDWARE overrides.
    tools_hardware: bool = False
    # Offer org.vilna.mcp.reminders. Off until measured; GLOXI_REMINDERS overrides.
    tools_reminders: bool = False
    # Offer org.vilna.mcp.speedtest. Off until measured; GLOXI_SPEEDTEST overrides.
    tools_speedtest: bool = False
    # A morning digest from calendar, backup and health (gloxi.morning_digest). Off until measured.
    tools_morning_digest: bool = False
    # Digest, weekly check and quiet time the person asked for (gloxi.schedule). Off until measured.
    tools_schedule: bool = False
    # "Why does it not work" from failed services, health, backups (gloxi.why_flow). Off by default.
    tools_why_flow: bool = False
    # "Is this a scam?" about a pasted message, by fixed rules (gloxi.scam_check). Off by default.
    tools_scam_check: bool = False
    # "Explain this letter": an official letter read by the program (gloxi.official_letter).
    tools_official_letter: bool = False
    # [memory] (ADR 0040): remember what the person asks to; on by default.
    memory_enabled: bool = True
    memory_share_with_cloud: bool = False
    # Frequent requests as fixed steps (gloxi.recipes, gloxi.secretary). On since 0.3.
    tools_recipes: bool = True
    # Recipes for freelancers (gloxi.freelance, issue #783). Off until measured.
    tools_freelance: bool = False
    # Requests of several steps, run by the program (gloxi.compound); off until measured.
    tools_compound: bool = False
    # Gloxi's own list of changes: "what did you do", "undo" (gloxi.actionlog). Off until measured.
    tools_action_log: bool = False
    # How each message went, no text (gloxi.usage_log): on in test builds, off from 1.0.
    tools_usage_log: bool = usage_log.TEST_BUILD
    # Gloxi for other programs (gloxi.endpoint, ADR 0016): off until the person turns it on.
    apps_enabled: bool = False
    apps_port: int = DEFAULT_APPS_PORT
    # The code model's server for inline suggestions; empty: none yet, and they are refused.
    apps_fim_url: str = ""


def config_path(env: dict[str, str] | None = None) -> Path:
    env = os.environ if env is None else env
    base = env.get("XDG_CONFIG_HOME") or str(Path.home() / ".config")
    return Path(base) / "gloxi" / "config.toml"


def load_settings(path: Path | None = None, env: dict[str, str] | None = None) -> Settings:
    env = dict(os.environ) if env is None else env
    path = config_path(env) if path is None else path

    data: dict = {}
    try:
        exists = path.is_file()
    except OSError as exc:  # its folder cannot be looked into
        raise ConfigError(_("cannot read {path}: {reason}").format(path=path, reason=exc)) from exc
    if exists:
        try:
            data = tomllib.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError, RecursionError) as exc:  # also not UTF-8, too deep
            raise ConfigError(
                _("cannot read {path}: {reason}").format(path=path, reason=exc)
            ) from exc

    local = _table(data, "local", path)
    cloud = _table(data, "cloud", path)
    router = _table(data, "router", path)
    tools = _table(data, "tools", path)
    chat = _table(data, "chat", path)
    network = _table(data, "network", path)
    language = _table(data, "language", path)
    translate = _table(data, "translate", path)
    memory = _table(data, "memory", path)
    weather = _table(data, "weather", path)
    apps = _table(data, "apps", path)

    default_url = localkey.private_url("gloxi-model", env) or DEFAULT_LOCAL_URL
    local_endpoint = ModelEndpoint(
        url=_url(_get(env, "GLOXI_LOCAL_URL", local, "url", default_url), "[local] url"),
        model=_text(_get(env, "GLOXI_LOCAL_MODEL", local, "model", "local"), "[local] model"),
        timeout=_seconds(_get(env, "GLOXI_LOCAL_TIMEOUT", local, "timeout", 120)),
        api_key=_key_file(env.get("GLOXI_LOCAL_KEY_FILE", "")),
        slot=_slot(_get(env, "GLOXI_LOCAL_SLOT", local, "slot", 0)),
        repeat_penalty=_penalty(
            _get(env, "GLOXI_LOCAL_REPEAT_PENALTY", local, "repeat_penalty", 1.1)
        ),
        max_tokens=MAX_ANSWER_TOKENS,
    )

    cloud_endpoint = None
    cloud_url = _get(env, "GLOXI_CLOUD_URL", cloud, "url", "")
    if cloud_url:
        cloud_endpoint = ModelEndpoint(
            url=_url(cloud_url, "[cloud] url"),
            model=_text(_get(env, "GLOXI_CLOUD_MODEL", cloud, "model", ""), "[cloud] model"),
            timeout=_seconds(_get(env, "GLOXI_CLOUD_TIMEOUT", cloud, "timeout", 120)),
            api_key=_text(_get(env, "GLOXI_CLOUD_API_KEY", cloud, "api_key", ""), "api_key")
            or None,
        )
        if not cloud_endpoint.model:
            raise ConfigError(_("[cloud] needs a model name"))

    mode = _get(env, "GLOXI_ROUTER_MODE", router, "mode", "auto")
    if not isinstance(mode, str) or mode not in ROUTER_MODES:
        raise ConfigError(
            _("router mode must be one of {modes}, got {value}").format(
                modes=", ".join(ROUTER_MODES), value=repr(mode)
            )
        )
    policy = RouterPolicy(
        mode=mode,
        cloud_allowed=_flag(_get(env, "GLOXI_CLOUD_ALLOWED", router, "cloud_allowed", False)),
        long_message_chars=_characters(_get(env, "", router, "long_message_chars", 1500)),
        mask_cloud=_flag(_get(env, "GLOXI_MASK_CLOUD", router, "mask_cloud", True)),
        mask_strict=_flag(_get(env, "GLOXI_MASK_STRICT", router, "mask_strict", False)),
    )
    if policy.cloud_allowed and cloud_endpoint is None:
        raise ConfigError(_("cloud_allowed is on, but no [cloud] url is configured"))

    picker = _get(env, "GLOXI_TOOLS_PICKER", tools, "picker", "bm25")
    if not isinstance(picker, str) or picker not in TOOLS_PICKERS:
        raise ConfigError(f"tools picker must be one of {', '.join(TOOLS_PICKERS)}, got {picker!r}")
    chat_help = _choice(
        _get(env, "GLOXI_CHAT_HELP", chat, "help", "inline"), CHAT_HELP_MODES, "help"
    )
    chat_hint = _choice(
        _get(env, "GLOXI_CHAT_LANGUAGE_HINT", chat, "language_hint", "inline"),
        CHAT_LANGUAGE_HINTS,
        "language_hint",
    )
    chat_live_data = _choice(
        _get(env, "GLOXI_CHAT_LIVE_DATA", chat, "live_data", "honest"),
        CHAT_LIVE_DATA_MODES,
        "live_data",
    )
    chat_context_budget = _flag(
        _get(env, "GLOXI_CHAT_CONTEXT_BUDGET", chat, "context_budget", False)
    )
    network_live_data = _choice(
        _get(env, "GLOXI_NETWORK_LIVE", network, "live_data", "ask"),
        NETWORK_LIVE_DATA_MODES,
        "live_data",
        section="network",
    )
    raw_prompt = data.get("system_prompt")
    system_prompt = (
        DEFAULT_SYSTEM_PROMPT
        if raw_prompt is None or raw_prompt == ""
        else _text(raw_prompt, "system_prompt")
    )
    return Settings(
        tools_websearch=_flag(_get(env, "GLOXI_WEBSEARCH", tools, "websearch", False)),
        tools_news=_flag(_get(env, "GLOXI_NEWS", tools, "news", False)),
        tools_rates=_flag(_get(env, "GLOXI_RATES", tools, "rates", False)),
        tools_reference=_flag(_get(env, "GLOXI_REFERENCE", tools, "reference", False)),
        open_meteo_credit=_flag(
            _get(env, "GLOXI_OPEN_METEO_CREDIT", tools, "open_meteo_credit", False)
        ),
        local=local_endpoint,
        cloud=cloud_endpoint,
        router=policy,
        weather_cache=_flag(_get(env, "GLOXI_WEATHER_CACHE", weather, "cache", False)),
        weather_daily_limit=_daily_limit(
            _get(env, "GLOXI_WEATHER_DAILY_LIMIT", weather, "daily_limit", 1000)
        ),
        system_prompt=system_prompt,
        tools_enabled=_flag(_get(env, "GLOXI_TOOLS", tools, "enabled", True)),
        tools_picker=picker,
        network_session_permission=_flag(
            _get(
                env,
                "GLOXI_NETWORK_SESSION_PERMISSION",
                network,
                "session_permission",
                True,
            )
        ),
        tools_own=_flag(_get(env, "GLOXI_TOOLS_OWN", tools, "own", True)),
        chat_help=chat_help,
        chat_language_hint=chat_hint,
        chat_remember_refusals=_flag(
            _get(env, "GLOXI_CHAT_REMEMBER_REFUSALS", chat, "remember_refusals", False)
        ),
        chat_live_data=chat_live_data,
        chat_web_answer=_flag(_get(env, "GLOXI_CHAT_WEB_ANSWER", chat, "web_answer", False)),
        chat_context_budget=chat_context_budget,
        network_live_data=network_live_data,
        start_server=_flag(_get(env, "GLOXI_START_SERVER", local, "start_server", True)),
        langid=_flag(_get(env, "GLOXI_LANGID", language, "langid", True)),
        tools_compact=_flag(_get(env, "GLOXI_TOOLS_COMPACT", tools, "compact", False)),
        translate_engine=_choice(
            _get(env, "GLOXI_TRANSLATE_ENGINE", translate, "engine", "model"),
            TRANSLATE_ENGINES,
            "engine",
        ),
        tools_weather=_flag(_get(env, "GLOXI_WEATHER", tools, "weather", True)),
        tools_hardware=_flag(_get(env, "GLOXI_HARDWARE", tools, "hardware", False)),
        tools_reminders=_flag(_get(env, "GLOXI_REMINDERS", tools, "reminders", False)),
        tools_morning_digest=_flag(
            _get(env, "GLOXI_MORNING_DIGEST", tools, "morning_digest", False)
        ),
        tools_schedule=_flag(_get(env, "GLOXI_SCHEDULE", tools, "schedule", False)),
        tools_why_flow=_flag(_get(env, "GLOXI_WHY_FLOW", tools, "why_flow", False)),
        tools_scam_check=_flag(_get(env, "GLOXI_SCAM_CHECK", tools, "scam_check", False)),
        tools_official_letter=_flag(
            _get(env, "GLOXI_OFFICIAL_LETTER", tools, "official_letter", False)
        ),
        memory_enabled=_flag(_get(env, "GLOXI_MEMORY", memory, "enabled", True)),
        memory_share_with_cloud=_flag(
            _get(env, "GLOXI_MEMORY_CLOUD", memory, "share_with_cloud", False)
        ),
        tools_recipes=_flag(_get(env, "GLOXI_RECIPES", tools, "recipes", True)),
        tools_freelance=_flag(_get(env, "GLOXI_FREELANCE", tools, "freelance", False)),
        tools_compound=_flag(_get(env, "GLOXI_COMPOUND", tools, "compound", False)),
        tools_action_log=_flag(_get(env, "GLOXI_ACTION_LOG", tools, "action_log", False)),
        tools_usage_log=_flag(
            _get(env, "GLOXI_USAGE_LOG", tools, "usage_log", usage_log.TEST_BUILD)
        ),
        tools_speedtest=_flag(_get(env, "GLOXI_SPEEDTEST", tools, "speedtest", False)),
        apps_enabled=_flag(_get(env, "GLOXI_APPS", apps, "enabled", False)),
        apps_port=_port(_get(env, "GLOXI_APPS_PORT", apps, "port", DEFAULT_APPS_PORT)),
        apps_fim_url=_fim_url(_get(env, "GLOXI_APPS_FIM_URL", apps, "fim_url", "")),
    )


def _port(raw) -> int:
    if isinstance(raw, bool) or (
        isinstance(raw, float) and (not math.isfinite(raw) or raw != int(raw))
    ):
        port = 0
    else:
        try:
            port = int(raw)
        except (TypeError, ValueError, OverflowError):
            port = 0
    if not 1024 <= port <= 65535:
        raise ConfigError(
            _("[apps] port must be a number from 1024 to 65535, got {value}").format(
                value=repr(raw)
            )
        )
    return port


def _fim_url(raw) -> str:
    """The code model's server: on this computer only, or nothing."""
    if raw in ("", None):
        return ""
    url = _url(raw, "[apps] fim_url")
    problem = address_problem(url, cloud=False)
    if problem:
        raise ConfigError(_("[apps] fim_url {problem}").format(problem=problem))
    if urlsplit(url).hostname not in ("127.0.0.1", "localhost", "::1"):
        raise ConfigError(_("[apps] fim_url must be a server on this computer"))
    return url.rstrip("/")


def _choice(value: object, allowed: tuple[str, ...], name: str, section: str = "chat") -> str:
    if not isinstance(value, str) or value not in allowed:
        raise ConfigError(f"[{section}] {name} must be one of {', '.join(allowed)}, got {value!r}")
    return value


def _key_file(name: str) -> str | None:
    """The key of a model server Gloxi did not start (vilna-llm.service, ADR 0025)."""
    if not name:
        return None
    try:
        # A pipe would never answer, a huge file would fill the memory: look first.
        info = os.stat(name)
        if not stat.S_ISREG(info.st_mode):
            raise ConfigError(
                _("cannot read the local model key {name}: not a file").format(name=name)
            )
        if info.st_size > MAX_KEY_FILE:
            raise ConfigError(f"{name} does not hold a key")
        key = Path(name).read_text(encoding="ascii").strip()
    except FileNotFoundError:
        # The shared model has not started yet (no weights): Gloxi still
        # starts and says the model is not running when asked.
        return None
    except (OSError, UnicodeDecodeError) as exc:
        raise ConfigError(
            _("cannot read the local model key {name}: {reason}").format(name=name, reason=exc)
        ) from exc
    if not key or len(key) > MAX_KEY or not all(c.isprintable() and not c.isspace() for c in key):
        raise ConfigError(f"{name} does not hold a key")
    return key


MAX_KEY = 512
MAX_KEY_FILE = 4096
MAX_TIMEOUT = 3600.0  # seconds; longer is no answer at all
MAX_CHARS = 10_000_000


def _text(raw, name: str) -> str:
    if not isinstance(raw, str):
        raise ConfigError(_("{name} must be text, got {value}").format(name=name, value=repr(raw)))
    return raw


def _url(raw, name: str) -> str:
    return _text(raw, name).rstrip("/")


def address_problem(url: str, *, cloud: bool = False) -> str | None:
    """Why a client cannot use ``url``, or None. The cloud only over https."""
    if not cloud and localkey.socket_path(url) is not None:
        return None
    try:
        parts = urlsplit(url)
        parts.port  # noqa: B018 - raises for a port that is not a number or out of range
    except ValueError as exc:  # [::1 , :abc, 65536
        return _("not an address: {url} ({reason})").format(url=repr(url), reason=exc)
    host = parts.hostname or ""
    if parts.scheme not in ("http", "https") or not host or not host.isascii():
        return _("must be an http:// or https:// address, got {url}").format(url=repr(url))
    if parts.port == 0:
        return _("port 0 is not a port to listen on: {url}").format(url=repr(url))
    if cloud and parts.scheme != "https" and host not in ("127.0.0.1", "localhost", "::1"):
        # The key and every message would cross the internet unencrypted.
        return _("must start with https://, got {url}").format(url=repr(url))
    return None


def check_addresses(settings: Settings) -> Settings:
    """``settings`` if a client can open its addresses, else a ConfigError (not a crash)."""
    endpoints = (("[local]", settings.local, False), ("[cloud]", settings.cloud, True))
    for name, endpoint, cloud in endpoints:
        problem = address_problem(endpoint.url, cloud=cloud) if endpoint else None
        if problem:
            raise ConfigError(_("{name} url {problem}").format(name=name, problem=problem))
    return settings


def _seconds(raw) -> float:
    if isinstance(raw, bool):
        raise ConfigError(
            _("timeout must be a number of seconds, got {value}").format(value=repr(raw))
        )
    value = _number(raw, "timeout")
    if not 0 < value <= MAX_TIMEOUT:  # also NaN
        raise ConfigError(
            _("timeout must be between 0 and {max} seconds, got {value}").format(
                max=f"{MAX_TIMEOUT:.0f}", value=repr(raw)
            )
        )
    return value


def _characters(raw) -> int:
    value = _number(raw, "long_message_chars") if not isinstance(raw, bool) else math.nan
    if not 1 <= value <= MAX_CHARS or value != int(value):  # must be a whole number >= 1
        raise ConfigError(
            _("long_message_chars must be between 1 and {max}, got {value}").format(
                max=MAX_CHARS, value=repr(raw)
            )
        )
    return int(value)


def _daily_limit(raw) -> int:
    """Requests allowed to one forecast host in a UTC day. 0 means none."""
    value = _number(raw, "daily_limit") if not isinstance(raw, bool) else math.nan
    if not 0 <= value <= 1_000_000 or value != int(value):
        raise ConfigError(f"daily_limit must be a whole number from 0 to 1000000, got {raw!r}")
    return int(value)


def _table(data: dict, name: str, path: Path) -> dict:
    value = data.get(name, {})
    if not isinstance(value, dict):
        raise ConfigError(_("{path}: [{name}] must be a table").format(path=path, name=name))
    return value


def _get(env: dict[str, str], env_name: str, table: dict, key: str, default):
    if env_name and env.get(env_name):
        return env[env_name]
    value = table.get(key)
    return default if value is None or value == "" else value


def _number(raw, name: str) -> float:
    try:
        return float(raw)
    except (TypeError, ValueError) as exc:
        raise ConfigError(
            _("{name} must be a number, got {value}").format(name=name, value=repr(raw))
        ) from exc


def _flag(raw) -> bool:
    if isinstance(raw, bool):
        return raw
    text = str(raw).strip().lower()
    if text in ("1", "true", "yes", "on"):
        return True
    if text in ("0", "false", "no", "off", ""):
        return False
    raise ConfigError(_("expected true or false, got {value}").format(value=repr(raw)))
