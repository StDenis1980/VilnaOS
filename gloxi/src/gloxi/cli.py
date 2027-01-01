# SPDX-License-Identifier: GPL-3.0-or-later
"""Command-line chat with Gloxi.

This is the developer front end for the 0.1 preview; the GTK window
uses the same ``Conversation``.
"""

from __future__ import annotations

import argparse
import contextlib
import os
import signal
import sys
import webbrowser
from collections.abc import Callable
from contextlib import ExitStack
from dataclasses import replace
from gettext import gettext as _
from typing import TextIO

import httpx

from gloxi import (
    __version__,
    ai_notice,
    check,
    child,
    crash,
    freelance,
    lang_hint,
    net_live,
    netspeed,
    upgrade,
    vpn_request,
)
from gloxi import (
    memory as memory_store,
)
from gloxi import (
    usage_log as usage,
)
from gloxi.backup_intro import BackupIntro, Turn, backup_intro
from gloxi.bad_answer import BadAnswerTalk, last_exchange
from gloxi.chat import Conversation
from gloxi.config import (
    ROUTER_MODES,
    ConfigError,
    Settings,
    check_addresses,
    config_path,
    load_settings,
)
from gloxi.engine import (
    DECIMAL_POINT,
    LARGE_MODEL,
    LARGE_MODEL_MIN_RAM,
    Engine,
    EngineError,
    ModelFile,
    Plan,
    download,
    human_size,
    model_name,
    plan,
    total_ram,
)
from gloxi.feedback import FeedbackTalk, wants_feedback
from gloxi.i18n import N_, setup
from gloxi.llm import ChatClient, ModelError, ModelUnavailable
from gloxi.privacy import guard_factory
from gloxi.router import CloudNotAllowed, Route, Router, Target
from gloxi.sandro_local import start_if_needed
from gloxi.tools import ToolOutcome, file_tools
from gloxi.upgrade import SpeedResult, measure_speed
from gloxi.usage_log import UsageLog
from gloxi.usage_share import UsageShare
from gloxi.vpn_intro import VpnIntro, vpn_intro

HELP = N_(
    "Commands: /local <text> or /cloud <text> picks the model for one message, "
    "/reset clears the conversation, /backup sets up backups, /vpn sets up a VPN, "
    "/feedback reports a problem "
    "or suggests something, /exit quits."
)

LLAMA_HINT = N_(
    "Is llama-server running? For example:\n"
    "  llama-server -m model.gguf --port 8080\n"
    "or point Gloxi elsewhere with GLOXI_LOCAL_URL."
)

UNMASKED_WARNING = N_(
    "Note: masking is off (mask_cloud = false), so messages sent to the cloud are NOT masked."
)


MODEL_CONSENT = N_(
    "Gloxi needs a language model on this computer to answer. It is {name}, "
    "{size}, licence {licence}, from {source}. It will be kept in {folder}. "
    "Only the file is downloaded: nothing about you is sent."
)

UPGRADE_CONSENT = N_(
    "This computer is fast enough for a better model: {name}, {size}, licence {licence}, "
    "from {source}. It answers better, in Ukrainian too; Gloxi expects about {speed} "
    "tokens per second here. It will be kept in {folder}, next to the current model, "
    "and Gloxi will use it from the next start. Only the file is downloaded: nothing "
    "about you is sent."
)

NO_SERVER_HINT = N_(
    "No language model answers at {url}, and Gloxi cannot start one here: "
    "it will not be able to answer."
)

NO_MODEL_HINT = N_("There is no language model yet. Run gloxi in a terminal once to download it.")

NO_MODEL_EXIT = N_(
    "Without a language model Gloxi cannot answer. Run gloxi again when you want to download it."
)

YES = {"y", "yes", "т", "так"}


class NoModel(Exception):
    """The model is needed but missing: declined, failed to download or to start."""


def with_eta(text: str, folder, size: int) -> str:
    """``text`` and, when the person measured the internet today, how long the download takes."""
    line = netspeed.eta_for(folder, size)
    return f"{text} {line}" if line else text


def model_consent_text(p: Plan) -> str:
    text = _(MODEL_CONSENT).format(
        name=p.model.name,
        size=human_size(p.model.size),
        licence=p.model.licence,
        source=_(p.model.source),
        folder=p.folder,
    )
    return with_eta(text, p.folder, p.model.size)


def upgrade_consent_text(folder, expected: float, model: ModelFile = LARGE_MODEL) -> str:
    text = _(UPGRADE_CONSENT).format(
        name=model.name,
        size=human_size(model.size),
        licence=model.licence,
        source=_(model.source),
        speed=human_number(expected),
        folder=folder,
    )
    return with_eta(text, folder, model.size)


def human_number(value: float) -> str:
    return f"{value:.1f}".replace(".", _(DECIMAL_POINT))


def prepare_engine(
    settings: Settings,
    *,
    read: Callable[[str], str] = input,
    out: TextIO = sys.stdout,
    interactive: bool = True,
    planner: Callable[..., Plan] = plan,
    fetch: Callable[..., object] = download,
    engine_type: Callable[..., Engine] = Engine,
    ram: int | None | Callable[[], int | None] = total_ram,
    measure: Callable[..., SpeedResult] = measure_speed,
    machine: Callable[..., upgrade.Machine] = upgrade.this_machine,
) -> Engine | None:
    """Start the bundled model if needed; download it first only after a yes.

    On a 16 GB computer, once, the speed test may then offer a larger model.

    Raises ``NoModel`` if the model is needed and still missing afterwards.
    """
    p = planner(settings.local.url, start_server=settings.start_server)
    if p.action == "none":
        # Said now, not only after the first message (gloxi chat without a model).
        print(_(NO_SERVER_HINT).format(url=settings.local.url), file=out)
        return None
    if p.action == "ready":
        return None
    model_path = p.model_path
    if p.action == "download":
        if not interactive:
            print(_(NO_MODEL_HINT), file=out)
            return None
        print(model_consent_text(p), file=out)
        try:
            answer = read(_("Download it now? [y/N] ")).strip().casefold()
        except (EOFError, KeyboardInterrupt):
            answer = ""
        if answer not in YES | {_("yes").casefold()}:
            print(_("Not downloaded. Gloxi will ask again next time."), file=out)
            raise NoModel
        try:
            model_path = fetch(p.model, p.folder, progress=_percent_printer(out))
        except (EngineError, KeyboardInterrupt) as exc:
            print("\n" + _("The model was not downloaded: {why}").format(why=exc), file=out)
            raise NoModel from None
        print("\n" + _("The model is ready."), file=out)
    print(_("Starting {name} on this computer…").format(name=model_name(model_path)), file=out)
    engine = engine_type(p.binary, model_path, settings.local.url)
    try:
        engine.start()
    except EngineError as exc:
        print(_("The model could not be started: {why}").format(why=exc), file=out)
        raise NoModel from None
    if interactive:
        ram_now = ram() if callable(ram) else ram
        _offer_large_model(p, settings, ram_now, read, out, fetch, measure, machine)
    return engine


def _offer_large_model(p, settings, ram, read, out, fetch, measure, machine) -> None:
    """The speed test of gloxi.upgrade and, if it says so, the question."""
    if upgrade.needs_test(p, ram):
        print(_("Checking how fast this computer runs the model (about a minute)…"), file=out)
        try:
            upgrade.record_result(p.folder, measure(settings.local.url))
        except (httpx.HTTPError, ValueError, OSError):
            return  # try again next time; the chat must not wait for this
    if ram is None or ram < LARGE_MODEL_MIN_RAM:
        return
    offer = upgrade.should_offer(p.folder, machine(p.folder, ram))
    if offer is None:
        return
    mbit = netspeed.load_measurement(p.folder)
    if mbit is not None and netspeed.is_slow(mbit):
        # Not a "no": the question is kept for a start on a faster network.
        print(
            _(
                "The internet is slow now ({speed} Mbit/s, measured today), so Gloxi will offer "
                "the better model later, on a faster network."
            ).format(speed=human_number(mbit)),
            file=out,
        )
        return
    print(upgrade_consent_text(p.folder, offer.expected, offer.model), file=out)
    try:
        answer = read(_("Download it now? [y/N] ")).strip().casefold()
    except (EOFError, KeyboardInterrupt):
        answer = ""
    yes = answer in YES | {_("yes").casefold()}
    upgrade.record_answer(p.folder, yes, offer.model)
    if not yes:
        print(_("Gloxi keeps the current model and will not ask again."), file=out)
        return
    try:
        fetch(offer.model, p.folder, progress=_percent_printer(out))
    except (EngineError, KeyboardInterrupt) as exc:
        print("\n" + _("The model was not downloaded: {why}").format(why=exc), file=out)
        upgrade.record_answer_reset(p.folder)
        return
    print("\n" + _("The model is ready. Gloxi will use it from the next start."), file=out)


def _percent_printer(out):
    last = -1

    def progress(done: int, total: int) -> None:
        nonlocal last
        percent = done * 100 // max(total, 1)
        if percent != last:
            last = percent
            out.write("\r" + _("Downloading the model: {percent}%").format(percent=percent))
            out.flush()

    return progress


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="gloxi", description=_("Chat with Gloxi."))
    parser.add_argument("--version", action="version", version=f"gloxi {__version__}")
    parser.add_argument("--url", help=_("local OpenAI-compatible endpoint (default: llama-server)"))
    parser.add_argument("--model", help=_("local model name to request"))
    parser.add_argument("--mode", choices=ROUTER_MODES, help=_("where messages go (default: auto)"))
    sub = parser.add_subparsers(dest="command")
    sub.add_parser("chat", help=_("interactive chat (default)"))
    ask = sub.add_parser("ask", help=_("ask one question and exit"))
    ask.add_argument("question", nargs="+")
    sub.add_parser("check", help=_("will this computer run the local model well?"))
    tm = sub.add_parser(
        "translate-model", help=_("download the translation model for [translate] engine")
    )
    tm.add_argument("--yes", action="store_true", help=_("do not ask before downloading"))
    sub.add_parser("wake", help=_("start gloxid at login so it is ready (Vilna)"))
    voice = sub.add_parser(
        "voice", help=_("speech on this computer: status, download, say, listen")
    )
    voice.add_argument("action", choices=("status", "download", "say", "listen"))
    voice.add_argument("text", nargs="*", help=_("for say: what to read aloud"))
    voice.add_argument("--lang", help=_("language code (uk, en, es, pl, de, fr, it, ro, cs, lt)"))
    apps = sub.add_parser(
        "apps", help=_("keys of programs, such as code editors, that may use Gloxi")
    )
    apps.add_argument("action", choices=("list", "add", "revoke", "code-model"))
    apps.add_argument("name", nargs="*", help=_("the program, for example VS Code"))
    apps.add_argument(
        "--yes", action="store_true", help="code-model: do not ask before downloading"
    )
    memory = sub.add_parser(
        "memory", help="what Gloxi remembers about you: list, forget, clear, status, import"
    )
    memory.add_argument("action", choices=("list", "forget", "clear", "status", "import"))
    memory.add_argument("target", nargs="?", help="forget: the number; import: the file or -")
    memory.add_argument("--keep", help="import: the entries to save, like 1,3-5")
    used = sub.add_parser("usage", help="how Gloxi worked: times, functions and errors, no text")
    used.add_argument("--clear", action="store_true", help="delete the record")
    used.add_argument("--forget", action="store_true", help="stop sending and delete what was sent")
    return parser


def _code_model(assume_yes: bool) -> int:
    """The person asks for the code model for inline suggestions; say what it is, then fetch."""
    from gloxi.check import free_space
    from gloxi.engine import CODE_MODEL, EngineError, download, human_size, models_dir, verified

    folder = models_dir()
    if verified(CODE_MODEL, folder) is not None:
        print(f"{CODE_MODEL.name} is already here: {folder}")
        return 0
    print(
        f"Code model for inline suggestions: {CODE_MODEL.name}, {human_size(CODE_MODEL.size)}, "
        f"from {_(CODE_MODEL.source)}, licence {CODE_MODEL.licence}. It will be kept in {folder}."
    )
    eta = netspeed.eta_for(folder, CODE_MODEL.size)
    if eta:
        print(eta)
    free = free_space(folder)
    if free is not None and free < CODE_MODEL.size * 1.1:
        print(f"Not enough free space: {human_size(free)}.", file=sys.stderr)
        return 1
    if not assume_yes and (not sys.stdin.isatty() or input("Download it? [y/N] ").lower() != "y"):
        return 1
    try:
        download(
            CODE_MODEL,
            folder,
            progress=lambda done, total: print(
                f"\r{human_size(done)} / {human_size(total)}", end="", file=sys.stderr
            ),
        )
    except EngineError as exc:
        print(f"\ngloxi: {exc}", file=sys.stderr)
        return 1
    print("\nDone. Gloxi starts it with [apps] enabled = true, the next time it starts.")
    return 0


def _apps(action: str, name: str, assume_yes: bool = False) -> int:
    """``gloxi apps``: give a program its own key, list the programs, take a key back."""
    from gloxi.appkeys import AppKeyError, KeyStore

    if action == "code-model":
        return _code_model(assume_yes)
    store = KeyStore()
    try:
        if action == "list":
            keys = store.load()
            if not keys:
                print(_('No program has a key yet. Make one: gloxi apps add "VS Code"'))
            for key in keys:
                print(f"{key.name}\t{key.created}")
            return 0
        if not name:
            print(_("gloxi apps {action}: name the program").format(action=action), file=sys.stderr)
            return 2
        if action == "add":
            key = store.add(name)
            print(
                _("Key for {name} (shown only now; Gloxi keeps only its hash):").format(name=name)
            )
            print(key)
            return 0
        if store.revoke(name):
            print(_("{name} can no longer use Gloxi.").format(name=name))
            return 0
        print(_("{name} has no key.").format(name=name), file=sys.stderr)
        return 1
    except AppKeyError as exc:
        print(f"gloxi: {exc}", file=sys.stderr)
        return 1


def split_command(text: str) -> tuple[Target | None, str]:
    """``/cloud hi`` → ("cloud", "hi"); anything else is left alone."""
    for target in ("local", "cloud"):
        prefix = f"/{target}"
        if text == prefix or text.startswith(prefix + " "):
            return target, text[len(prefix) :].strip()
    return None, text


def route_label(route: Route, router: Router) -> str:
    if route.target == "local":
        return _("[local]")
    if router.masks_cloud:
        return _("[cloud: {host}, masked]").format(host=route.destination)
    return _("[cloud: {host}, not masked]").format(host=route.destination)


def tool_note(outcome: ToolOutcome) -> str:
    return f"\n[{outcome.summary()}]\n"


def _answer(
    conversation: Conversation, text: str, out: TextIO, *, force: Target | None = None
) -> bool:
    conversation.on_tool = lambda outcome: out.write(tool_note(outcome))
    try:
        route = conversation.route(text, force=force)
        out.write(route_label(route, conversation.router) + " ")
        for piece in conversation.ask(text, route):
            out.write(piece)
            out.flush()
        if conversation.last_origin:
            out.write(f"\n({conversation.last_origin})")
    except CloudNotAllowed as exc:
        print(f"\n{exc}", file=sys.stderr)
        return False
    except ModelUnavailable as exc:
        hint = _(LLAMA_HINT) if conversation.last_route.target == "local" else ""
        print(f"\n{exc}\n{hint}".rstrip(), file=sys.stderr)
        return False
    except ModelError as exc:
        print(f"\n{exc}", file=sys.stderr)
        return False
    out.write("\n")
    return True


def repl(
    conversation: Conversation,
    *,
    read: Callable[[str], str] = input,
    out: TextIO = sys.stdout,
    intro: BackupIntro | None = None,
    feedback: FeedbackTalk | None = None,
    open_url: Callable[[str], object] = webbrowser.open,
    vpn: VpnIntro | None = None,
    bad_answer: BadAnswerTalk | None = None,
) -> int:
    feedback = feedback or FeedbackTalk()
    share = UsageShare(conversation.usage_log) if conversation.usage_log is not None else None
    if share is not None:
        conversation.after_usage = share.send_if_due
    bad_answer = bad_answer or BadAnswerTalk(
        last=lambda: last_exchange(conversation.history),
        where=lambda: conversation.last_route.target if conversation.last_route else "local",
    )
    print(f"Gloxi {__version__}. {_(HELP)}", file=out)
    # Gloxi's first words in a conversation: it is an AI (ADR 0033).
    print(ai_notice.notice(), file=out)
    router = conversation.router
    if router.cloud_enabled:
        print(_("Cloud: on ({mode} mode).").format(mode=router.policy.mode), file=out)
        if not router.masks_cloud:
            print(_(UNMASKED_WARNING), file=out)
    else:
        print(_("Cloud: off. Everything stays on this computer."), file=out)
    # One first-run talk per start: backups first, the VPN the next time;
    # a VPN chosen in the installer wizard first (gui/controller.py).
    # Not in a script that pipes its messages in: the question would eat one.
    if share is not None and share.offer() and sys.stdin.isatty():
        run_usage_talk(share, share.start(), read, out)
    elif vpn and vpn.chosen():
        run_intro(vpn, read, out, open_url)
    elif intro and intro.due():
        run_intro(intro, read, out)
    elif vpn and vpn.due():
        run_intro(vpn, read, out, open_url)
    while True:
        try:
            text = read("> ").strip()
        except (EOFError, KeyboardInterrupt):
            print(file=out)
            return 0
        if not text:
            continue
        if text in ("/exit", "/quit"):
            return 0
        if text == "/reset":
            conversation.reset()
            print(_("Conversation cleared."), file=out)
            print(ai_notice.notice(), file=out)
            continue
        if text == "/stats" and share is not None:
            run_usage_talk(share, share.start(), read, out)
            continue
        if text == "/vpn" or vpn_request.wants(text):
            if vpn:
                run_intro(vpn, read, out, open_url, manage=True)
            else:
                print(_("The VPN needs Vilna and Sandro, and Sandro is not running."), file=out)
            continue
        if text == "/backup":
            if intro:
                run_intro(intro, read, out)
            else:
                print(_("Backups need Sandro, and it is not running."), file=out)
            continue
        if text == "/help":
            print(_(HELP), file=out)
            continue
        if text == "/settings" or text.startswith("/settings "):
            print(_settings_reply(text, conversation), file=out)
            continue
        if text == "/feedback" or text.startswith("/feedback ") or wants_feedback(text):
            first = text.removeprefix("/feedback") if text.startswith("/feedback") else ""
            run_feedback(feedback, feedback.start(first), read, out, open_url)
            continue
        if text in ("/badanswer", "/bad"):
            run_bad_answer(bad_answer, bad_answer.start(), read, out)
            continue
        force, text = split_command(text)
        if not text:
            print(_(HELP), file=out)
            continue
        try:
            _answer(conversation, text, out, force=force)
        except KeyboardInterrupt:
            print("\n" + _("(interrupted)"), file=out)


def run_usage_talk(talk: UsageShare, turn: Turn, read: Callable[[str], str], out: TextIO) -> None:
    """``/stats`` in the terminal; Ctrl+D or /cancel leaves it."""
    while True:
        print(f"\nGloxi: {turn.render()}", file=out)
        if turn.done:
            break
        try:
            text = read("> ").strip()
        except (EOFError, KeyboardInterrupt):
            text = "/cancel"
        turn = talk.cancel() if text == "/cancel" else talk.answer(text)
    print(file=out)


def run_bad_answer(
    talk: BadAnswerTalk, turn: Turn, read: Callable[[str], str], out: TextIO
) -> None:
    """``/badanswer`` in the terminal; Ctrl+D or /cancel leaves it."""
    while True:
        print(f"\nGloxi: {turn.render()}", file=out)
        if turn.done:
            break
        try:
            text = read("> ").strip()
        except (EOFError, KeyboardInterrupt):
            text = "/cancel"
        turn = talk.cancel() if text == "/cancel" else talk.answer(text)
    print(file=out)


def run_feedback(
    talk: FeedbackTalk,
    turn: Turn,
    read: Callable[[str], str],
    out: TextIO,
    open_url: Callable[[str], object],
) -> None:
    """``/feedback`` in the terminal (ADR 0018); Ctrl+D or /cancel leaves it."""
    while True:
        print(f"\nGloxi: {turn.render()}", file=out)
        if turn.done:
            break
        try:
            text = read("> ").strip()
        except (EOFError, KeyboardInterrupt):
            text = "/cancel"
        turn = talk.cancel() if text == "/cancel" else talk.answer(text)
    if talk.url:
        # No browser: the address is already on the screen.
        with contextlib.suppress(Exception):
            open_url(talk.url)
    print(file=out)


def run_intro(
    intro: BackupIntro | VpnIntro,
    read: Callable[[str], str],
    out: TextIO,
    open_url: Callable[[str], object] = webbrowser.open,
    *,
    manage: bool = False,
) -> None:
    """A first-run talk (backups, VPN) in the terminal; Ctrl+D leaves it.

    ``manage``: ``/vpn``, which connects and disconnects a VPN once it is set up.
    """
    turn = intro.manage() if manage and isinstance(intro, VpnIntro) else intro.start()
    while turn is not None:
        print(f"\nGloxi: {turn.render()}", file=out)
        if turn.open_uri:
            print(turn.open_uri, file=out)
            open_url(turn.open_uri)
        if turn.launch:
            print(_("Open the app: {app}").format(app=turn.launch), file=out)
        if turn.done:
            break
        try:
            text = read("> ").strip()
        except (EOFError, KeyboardInterrupt):
            print(file=out)
            break
        turn = intro.answer(text)
    print(file=out)


def _settings_reply(text: str, conversation: Conversation) -> str:
    """Show or change [network] live_data (the person's /settings command)."""
    path = config_path()
    mode, source = net_live.effective_mode(path)

    def write(new: str) -> None:
        net_live.write_file_mode(path, new)
        if source != "env":
            conversation.network_live_data = new

    return net_live.settings_command(
        text,
        mode=mode,
        source=source,
        set_mode=write,
        env_overrides=source == "env",
    )


def _settings(args: argparse.Namespace) -> Settings:
    settings = load_settings()
    overrides = {}
    if args.url:
        overrides["url"] = args.url.rstrip("/")
    if args.model:
        overrides["model"] = args.model
    if overrides:
        settings = replace(settings, local=replace(settings.local, **overrides))
    if args.mode:
        settings = replace(settings, router=replace(settings.router, mode=args.mode))
    return check_addresses(settings)


def _leave(signum: int, _frame: object) -> None:
    raise SystemExit(128 + signum)


# English only: an advanced command, its text is not in the catalogs yet (the
# translation of its few lines goes with the model leaving "experimental").
def _translate_model(assume_yes: bool) -> int:
    """The person asks for the translation model; ask again for the size, then fetch."""
    from gloxi import translate_madlad as tm
    from gloxi.check import free_space
    from gloxi.engine import EngineError, human_size, models_dir

    folder = models_dir()
    free = free_space(folder)
    first = tm.FILES[0]
    print(
        _("Translation model: {source}, {size}, licence {licence}.").format(
            source=first.source, size=human_size(tm.TOTAL_SIZE), licence=first.licence
        )
    )
    eta = netspeed.eta_for(folder, tm.TOTAL_SIZE)
    if eta:
        print(eta)
    if free is not None and free < tm.TOTAL_SIZE * 1.1:
        print(_("Not enough free space: {size}.").format(size=human_size(free)), file=sys.stderr)
        return 1
    if not assume_yes:
        if not sys.stdin.isatty():
            return 1
        try:
            answer = input(_("Download it now? [y/N] ")).strip().casefold()
        except (EOFError, KeyboardInterrupt):
            return 1
        if answer not in YES | {_("yes").casefold()}:
            return 1
    try:
        tm.download_model(
            folder,
            progress=lambda done, total: print(
                f"\r{human_size(done)} / {human_size(total)}", end="", file=sys.stderr
            ),
        )
    except EngineError as exc:
        print(f"\ngloxi: {exc}", file=sys.stderr)
        return 1
    done = _(
        'Done. Turn it on with [translate] engine = "madlad" in the settings; it also '
        "needs the ctranslate2 and sentencepiece libraries."
    )
    print(f"\n{done}")
    return 0


def _usage(clear: bool, forget: bool) -> int:
    """``gloxi usage``: the record of test builds (gloxi.usage_log)."""
    log = UsageLog()
    if forget:
        why = UsageShare(log).forget()
        if why is not None:
            print(f"Not deleted on the server ({why}). Nothing more is sent. Try again later.")
            return 1
        print("Deleted on the server. Nothing more is sent.")
        return 0
    if clear:
        log.clear()
        print("Deleted.")
        return 0
    print(usage.summary(log.read()))
    print(f"\nFile: {log.path}")
    return 0


def main(argv: list[str] | None = None) -> int:
    setup()
    crash.install()
    args = build_parser().parse_args(argv)
    if args.command == "check":
        print(check.collect().render())
        return 0
    if args.command == "translate-model":
        return _translate_model(args.yes)
    if args.command == "wake":
        from gloxi.service import wake

        return 0 if wake() else 1
    if args.command == "voice":
        from gloxi.voice import cli as voice_cli

        return voice_cli.main(args.action, args.text, args.lang)
    if args.command == "memory":
        return memory_store.cli_main(args.action, args.target, keep=args.keep)
    if args.command == "usage":
        return _usage(args.clear, args.forget)
    if child.blocked(os.getuid()):
        print(child.blocked_message(), file=sys.stderr)
        return 1
    if args.command == "apps":
        return _apps(args.action, " ".join(args.name), args.yes)
    try:
        settings = _settings(args)
    except ConfigError as exc:
        print(f"gloxi: {exc}", file=sys.stderr)
        return 2
    in_child = child.mark_of(os.getuid()) is not None
    if in_child:
        settings = child.restrict(settings)

    # Closing the terminal (SIGHUP) or `kill` (SIGTERM) must stop the model
    # and Sandro too: leave through the ExitStack below, as Ctrl+C does.
    for signum in (signal.SIGTERM, signal.SIGHUP):
        signal.signal(signum, _leave)

    with ExitStack() as stack:
        try:
            engine = prepare_engine(settings, interactive=sys.stdin.isatty())
        except NoModel:
            if not settings.cloud:
                print(_(NO_MODEL_EXIT))
                return 1
            engine = None  # the cloud still answers
        if engine:
            stack.callback(engine.stop)
        local = stack.enter_context(ChatClient(settings.local))
        cloud = stack.enter_context(ChatClient(settings.cloud)) if settings.cloud else None
        router = Router(local, cloud, settings.router, guard_factory=guard_factory(settings.router))
        tty = sys.stdin.fileno() if sys.stdin.isatty() else None
        sandro = start_if_needed(settings.tools_enabled, confirm_fd=tty)
        if sandro:
            stack.callback(sandro.stop)
        tools = file_tools(
            settings.tools_enabled, picker=settings.tools_picker, own=settings.tools_own
        )
        if tools:
            tools.vilna_programs_only = in_child
            stack.callback(tools.close)
            if sandro:
                # Asking for a folder (Downloads): Sandro asks in the terminal, then restarts.
                tools.restart_sandro = sandro.restart
        conversation = Conversation(
            router,
            settings.system_prompt,
            tools=tools,
            help_mode=settings.chat_help,
            language_hint=settings.chat_language_hint,
            remember_refusals=settings.chat_remember_refusals,
            morning_digest=settings.tools_morning_digest,
            why_flow=settings.tools_why_flow,
            scam_check=settings.tools_scam_check,
            official_letters=settings.tools_official_letter,
            memory=memory_store.from_settings(settings),
            recipes=settings.tools_recipes,
            freelance_recipes=settings.tools_freelance,
            compound_requests=settings.tools_compound,
            translator=freelance.madlad_translator(settings.translate_engine)
            if settings.tools_freelance
            else None,
            action_log=settings.tools_action_log,
            usage_log=UsageLog() if settings.tools_usage_log else None,
            say_denial=True,
            live_data=settings.chat_live_data,
            network_live_data=settings.network_live_data,
            session_permission=settings.network_session_permission,
            ui_lang=lang_hint.ui_language(os.environ),
        )
        if args.command == "ask":
            force, text = split_command(" ".join(args.question))
            # Before the answer, where the answer goes when a person reads it
            # (stdout is a terminal), so 2>/dev/null does not hide it; a script
            # reading the answer from a pipe gets it on stderr.
            notice_to = sys.stdout if sys.stdout.isatty() else sys.stderr
            print(ai_notice.notice(), file=notice_to, flush=True)
            return 0 if _answer(conversation, text, sys.stdout, force=force) else 1
        intro = backup_intro(settings.tools_enabled)
        if intro:
            stack.callback(intro.close)
        vpn = vpn_intro(settings.tools_enabled)
        if vpn:
            stack.callback(vpn.close)
        return repl(conversation, intro=intro, vpn=vpn)
