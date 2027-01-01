# SPDX-License-Identifier: GPL-3.0-or-later
"""Toolkit-independent logic behind the chat window.

The window hands user input to ``ChatController.submit``; the controller
works out the route, streams the answer on a worker and reports back
through ``ChatView`` callbacks. Keeping GTK out of this module lets us
test it without a display.
"""

from __future__ import annotations

import logging
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from gettext import gettext as _
from typing import Protocol
from urllib.parse import urlsplit

import httpx

from gloxi import ai_notice, net_live, upgrade, vpn_request, where
from gloxi.backup_intro import BackupIntro, Turn
from gloxi.bad_answer import BadAnswerTalk, last_exchange
from gloxi.chat import Conversation
from gloxi.cli import model_consent_text, split_command, upgrade_consent_text
from gloxi.config import Settings, config_path
from gloxi.engine import (
    LARGE_MODEL,
    LARGE_MODEL_MIN_RAM,
    DownloadCancelled,
    Engine,
    EngineError,
    Plan,
    download,
    model_name,
    plan,
    total_ram,
)
from gloxi.feedback import FeedbackTalk, wants_feedback
from gloxi.gui.cards import card_view
from gloxi.llm import ContextFull, ModelError, ModelLoading, ModelUnavailable
from gloxi.router import CloudNotAllowed, NetworkRefused, Route, Router
from gloxi.starters import carries_material
from gloxi.tools import ToolOutcome
from gloxi.usage_share import UsageShare
from gloxi.vpn_intro import VpnIntro

log = logging.getLogger(__name__)

# Runs a callable on a worker; replaced by a synchronous runner in tests.
Runner = Callable[[Callable[[], None]], None]


def thread_runner(job: Callable[[], None]) -> None:
    threading.Thread(target=job, daemon=True).start()


class ChatView(Protocol):
    """What the controller needs from a window. Calls may come from a
    worker thread; a GTK window must forward them to the main loop."""

    def show_user_message(self, text: str) -> None: ...
    def start_answer(self, label: str) -> None: ...
    def append_answer(self, piece: str) -> None: ...
    def finish_answer(self, quiet: bool = False) -> None: ...
    def show_error(self, text: str) -> None: ...
    def set_busy(self, busy: bool) -> None: ...
    def show_note(self, text: str) -> None: ...
    # Optional: tell the person the model is still reading its prompt (a long warm-up).
    # def show_warming(self, on: bool) -> None: ...
    # Optional: a short line while the model prepares a function call (None clears it).
    # def show_status(self, text: str | None) -> None: ...
    # Optional: a view without cards (the terminal) gets a note instead.
    # def show_action(self, card: dict) -> None: ...
    # Optional: the machine-readable mark of the answer just started (ADR 0033).
    # def mark_answer(self, mark: dict) -> None: ...
    def open_uri(self, url: str) -> None: ...
    def launch_app(self, app_id: str) -> None: ...


def show_action(view: object, card: dict) -> None:
    """An action card if the view draws cards, else the same as a short note."""
    draw = getattr(view, "show_action", None)
    if callable(draw):
        draw(card)
    else:
        view.show_note(card_view(card).title)  # type: ignore[attr-defined]


def mark_answer(view: object, mark: dict) -> None:
    """Tell a view that draws marks that the answer just started is the model's."""
    draw = getattr(view, "mark_answer", None)
    if callable(draw):
        draw(mark)


def show_status(view: object, text: str | None) -> None:
    """Tell a view that supports it what the model is doing (not part of the answer)."""
    show = getattr(view, "show_status", None)
    if callable(show):
        show(text)


def show_outcome(view: object, outcome: ToolOutcome) -> None:
    draw = getattr(view, "show_action", None)
    if callable(draw):
        draw(outcome.card())
    else:
        view.show_note(outcome.summary())  # type: ignore[attr-defined]


def route_label(route: Route, masks_cloud: bool) -> str:
    return where.label(route, masks_cloud)


def mark_place(view: object, place: str) -> None:
    """Tell a view that draws it where the answer just started is being thought."""
    draw = getattr(view, "mark_place", None)
    if callable(draw):
        draw(place)


def show_origin(view: object, text: str) -> None:
    """Tell a view that draws it the line under the answer (gloxi.origin)."""
    draw = getattr(view, "show_origin", None)
    if callable(draw) and text:
        draw(text)


def cloud_status(conversation: Conversation) -> str:
    router = conversation.router
    if not router.cloud_enabled:
        return _("Cloud off: everything stays on this computer")
    if router.masks_cloud:
        return _("Cloud on, private data is masked")
    return _("Cloud on, masking is off: messages are NOT masked")


@dataclass(frozen=True)
class ModelChoice:
    mode: str  # auto | local | cloud
    label: str  # shown in the switcher
    detail: str  # where messages go, shown as its tooltip


def current_choice(router: Router) -> str:
    """The switcher's selection; with the cloud off every message is local."""
    return router.mode if router.cloud_enabled else "local"


def model_choices(router: Router) -> list[ModelChoice]:
    """The model switcher in the header: the cloud only when it is turned on."""
    local = router.local.endpoint.model
    if local == "local":  # the default name says nothing
        here = _("On this computer")
    else:
        here = _("{model}, on this computer").format(model=local)
    choices = [ModelChoice("local", _("Local"), here)]
    if router.cloud_enabled:
        cloud = router.cloud.endpoint
        host = urlsplit(cloud.url).hostname or cloud.url
        if router.masks_cloud:
            where = _("{model} at {host}, private data masked")
        else:
            where = _("{model} at {host}, NOT masked")
        choices.insert(
            0,
            ModelChoice(
                "auto",
                _("Auto"),
                _("Short messages stay on this computer, long ones go to the cloud"),
            ),
        )
        choices.append(ModelChoice("cloud", _("Cloud"), where.format(model=cloud.model, host=host)))
    return choices


class ChatController:
    def __init__(
        self,
        conversation: Conversation,
        view: ChatView,
        *,
        runner: Runner = thread_runner,
        intro: BackupIntro | None = None,
        feedback: FeedbackTalk | None = None,
        vpn: VpnIntro | None = None,
        bad_answer: BadAnswerTalk | None = None,
    ) -> None:
        self.conversation = conversation
        self.feedback = feedback or FeedbackTalk()
        self.bad_answer = bad_answer or BadAnswerTalk(
            last=lambda: last_exchange(conversation.history),
            where=lambda: conversation.last_route.target if conversation.last_route else "local",
        )
        self.view = view
        self.runner = runner
        self.intro = intro
        self.vpn = vpn
        # Test builds: the question about sending the usage log (gloxi.usage_share).
        self.usage: UsageShare | None = None
        if conversation.usage_log is not None:
            self.usage = UsageShare(conversation.usage_log)
            conversation.after_usage = self.usage.send_if_due
        self.busy = False
        # Set by the window: True once the person said no to the model download.
        self.model_declined: Callable[[], bool] = lambda: False
        # Gloxi's first message in a conversation says it is an AI (ADR 0033).
        self.disclosed = False
        conversation.on_tool = lambda outcome: show_outcome(view, outcome)
        conversation.on_status = lambda text: show_status(view, text)
        if callable(getattr(view, "show_weather", None)):
            conversation.on_weather = view.show_weather

    def _first_words(self, text: str | None = None) -> None:
        """Start Gloxi's first message of the conversation with the AI notice.

        Called right after ``start_answer``: the notice is the first piece of
        that answer, so it is shown, kept in the window and read aloud with
        it, but never enters the history the model gets.
        """
        if not self.disclosed:
            self.disclosed = True
            self.view.append_answer(ai_notice.notice(text) + "\n\n")

    def submit(self, raw: str) -> bool:
        """Handle one line of input. Returns False if it was ignored."""
        text = raw.strip()
        if not text or self.busy:
            return False
        if self.usage is not None and self.usage.active:
            self.view.show_user_message(text)
            if text == "/cancel":
                return self._talk_step(self.usage, self.usage.cancel, self._usage_label())
            return self._talk_step(self.usage, lambda: self.usage.answer(text), self._usage_label())
        if text == "/stats" and self.usage is not None:
            return self._talk_step(self.usage, self.usage.start, self._usage_label())
        if text == "/backup":
            return self.offer_intro(always=True)
        if text == "/vpn":
            return self.offer_vpn(always=True)
        if text == "/settings" or text.startswith("/settings "):
            return self._settings_command(text)
        if self.bad_answer.active:
            self.view.show_user_message(text)
            if text == "/cancel":
                return self._talk_step(self.bad_answer, self.bad_answer.cancel)
            return self._talk_step(self.bad_answer, lambda: self.bad_answer.answer(text))
        if text in ("/badanswer", "/bad"):
            return self._talk_step(self.bad_answer, self.bad_answer.start)
        if self.feedback.active:
            self.view.show_user_message(text)
            if text == "/cancel":
                return self._feedback_step(self.feedback.cancel)
            return self._feedback_step(lambda: self.feedback.answer(text))
        asks_to_report = wants_feedback(text) and not carries_material(text)
        if text == "/feedback" or text.startswith("/feedback ") or asks_to_report:
            first = text.removeprefix("/feedback") if text.startswith("/feedback") else ""
            if not text.startswith("/"):
                self.view.show_user_message(text)
            return self._feedback_step(lambda: self.feedback.start(first))
        if self.intro and self.intro.active:
            self.view.show_user_message(text)
            return self._intro_step(lambda: self.intro.answer(text))
        if self.vpn and self.vpn.active:
            self.view.show_user_message(text)
            return self._intro_step(lambda: self.vpn.answer(text), _("Gloxi, VPN"))
        # The button of the empty panel and the same request typed in words.
        if vpn_request.wants(text):
            return self.offer_vpn(always=True)
        force, text = split_command(text)
        if not text:
            return False
        try:
            route = self.conversation.route(text, force=force)
        except CloudNotAllowed:
            self.view.show_error(_("The cloud is turned off in the settings."))
            return False

        self.busy = True
        self.view.set_busy(True)
        self.view.show_user_message(text)
        self.view.start_answer(route_label(route, self.conversation.router.masks_cloud))
        mark_answer(self.view, ai_notice.mark(route.target))
        mark_place(self.view, where.place(route, self.conversation.router.masks_cloud))
        self._first_words(text)
        self.runner(lambda: self._stream(text, route))
        return True

    def _settings_command(self, text: str) -> bool:
        """Show or change [network] live_data (the person's /settings command)."""
        path = config_path()
        mode, source = net_live.effective_mode(path)

        def write(new: str) -> None:
            net_live.write_file_mode(path, new)
            if source != "env":
                self.conversation.network_live_data = new

        reply = net_live.settings_command(
            text,
            mode=mode,
            source=source,
            set_mode=write,
            env_overrides=source == "env",
        )
        self.view.show_user_message(text)
        self.view.start_answer(_("Gloxi"))
        self.view.append_answer(reply or "")
        self.view.finish_answer()
        return True

    def offer_intro(self, *, always: bool = False) -> bool:
        """The first-run talks: on start the one that is due, or /backup.

        One talk per start: backups first (design.md 2a), the VPN (ADR 0027)
        the next time, so a new person is not asked everything at once. A
        VPN the person chose in the installer wizard comes first: that
        question is answered, and installer.md step 14 puts the first-start
        steps before backups.
        """
        if self.busy:
            return False
        if not always and self.usage is not None and self.usage.offer():
            return self._talk_step(self.usage, self.usage.start, self._usage_label())
        if not always and self.vpn is not None and self.vpn.chosen():
            return self.offer_vpn()
        if self.intro is None:
            if always:
                self.view.show_error(_("Backups need Sandro, and it is not running."))
                return False
        elif always or self.intro.due():
            return self._intro_step(self.intro.start)
        return False if always else self.offer_vpn()

    def offer_vpn(self, *, always: bool = False) -> bool:
        """The VPN talk (ADR 0027): on start if due, or on /vpn."""
        if self.busy or self.vpn is None:
            if always and self.vpn is None:
                self.view.show_error(
                    _("The VPN needs Vilna and Sandro, and Sandro is not running.")
                )
            return False
        if not always and not self.vpn.due():
            return False
        # /vpn is the control (connect, disconnect); the first-run ask is the set-up talk.
        return self._intro_step(self.vpn.manage if always else self.vpn.start, _("Gloxi, VPN"))

    def _intro_step(self, step: Callable[[], Turn | None], label: str | None = None) -> bool:
        # Sandro may show its window and wait for the person: off the UI thread.
        self.busy = True
        self.view.set_busy(True)

        def job() -> None:
            try:
                turn = step()
                if turn is not None:
                    self.view.start_answer(label or _("Gloxi, backups"))
                    self._first_words()
                    self.view.append_answer(turn.render())
                    self.view.finish_answer()
                    if turn.open_uri:
                        self.view.open_uri(turn.open_uri)
                    if turn.launch:
                        self.view.launch_app(turn.launch)
            finally:
                self.busy = False
                self.view.set_busy(False)

        self.runner(job)
        return True

    def report_bad_answer(self) -> bool:
        """The window's "Bad answer" button: same as /badanswer."""
        return self.submit("/badanswer")

    def _usage_label(self) -> str:
        return _("Gloxi, test build")

    def _talk_step(
        self,
        talk: BadAnswerTalk | UsageShare,
        step: Callable[[], Turn],
        label: str | None = None,
    ) -> bool:
        # The record is masked and written off the UI thread, like /feedback.
        self.busy = True
        self.view.set_busy(True)

        def job() -> None:
            try:
                turn = step()
                self.view.start_answer(label or _("Gloxi, bad answer"))
                self._first_words()
                self.view.append_answer(turn.render())
                self.view.finish_answer()
                if turn.open_uri:
                    self.view.open_uri(turn.open_uri)
            finally:
                self.busy = False
                self.view.set_busy(False)

        self.runner(job)
        return True

    def report_problem(self) -> bool:
        """The window's "Report a problem" menu item: same as /feedback."""
        return self.submit("/feedback")

    def _feedback_step(self, step: Callable[[], Turn]) -> bool:
        # gloxi check may ask llama-server about the graphics: off the UI thread.
        self.busy = True
        self.view.set_busy(True)

        def job() -> None:
            try:
                turn = step()
                self.view.start_answer(_("Gloxi, feedback"))
                self._first_words()
                self.view.append_answer(turn.render())
                self.view.finish_answer()
                if turn.done and self.feedback.url:
                    self.view.open_uri(self.feedback.url)
            finally:
                self.busy = False
                self.view.set_busy(False)

        self.runner(job)
        return True

    def reset(self) -> None:
        if not self.busy:
            self.conversation.reset()
            # Not said again: Gloxi told the person once in this window, and the
            # empty window still shows it (9.12: it was repeated before every question).
            self.warm()

    # A warm-up quicker than this shows nothing (a new conversation is cached already).
    WARMING_NOTICE_AFTER = 2.0

    def warm(self) -> None:
        """Let the local model read the prompt and the functions before the next message."""
        self.runner(self._warm_with_notice)

    def _warm_with_notice(self) -> None:
        """Warm up; when it takes long, tell the person why the first answer waits (#410).

        On a computer without a GPU the first reading takes about half a minute
        (iapc VM, 8 GB, 2026-12-16: 18 s to the first word when asked at 12 s).
        """
        show = getattr(self.view, "show_warming", None)
        shown = threading.Event()

        def notice() -> None:
            shown.set()
            show(True)

        timer = None
        if callable(show):
            timer = threading.Timer(self.WARMING_NOTICE_AFTER, notice)
            timer.daemon = True
            timer.start()
        try:
            self.conversation.warm()
        finally:
            if timer is not None:
                timer.cancel()
                if shown.is_set():
                    show(False)

    # -- the model switcher and the header (the same calls as RemoteController) ---

    def choices(self) -> list[ModelChoice]:
        return model_choices(self.conversation.router)

    def current_choice(self) -> str:
        return current_choice(self.conversation.router)

    def set_mode(self, mode: str) -> bool:
        """Pick auto, local or cloud; False if the cloud is off or the mode unknown.

        Turning the cloud on in the middle of a conversation that has stayed on
        this computer keeps what was said here until the person decides
        (``held_back``, ``share_history``; brief 10.3): a switch alone never
        sends earlier messages away.
        """
        conv = self.conversation
        before = current_choice(conv.router)
        try:
            conv.router.set_mode(mode)
        except (CloudNotAllowed, ValueError):
            return False
        if before == "local" and mode != "local" and conv.history and not conv.sent_to_cloud:
            conv.hold_history_from_cloud()
        return True

    def held_back(self) -> int:
        """How many earlier messages the cloud does not get (0: nothing to decide)."""
        return self.conversation.cloud_from

    def share_history(self, share: bool) -> None:
        """The person's answer: send the earlier messages to the cloud too, or not."""
        if share:
            self.conversation.share_history_with_cloud()

    def cloud_status(self) -> str:
        return cloud_status(self.conversation)

    def _stream(self, text: str, route: Route) -> None:
        try:
            for piece in self.conversation.ask(text, route):
                self.view.append_answer(piece)
            show_origin(self.view, self.conversation.last_origin)
        except ModelUnavailable:
            if route.target == "local" and self.model_declined():
                # In the conversation, where the person looks: a toast is gone in seconds
                # and the empty answer bubble is hidden (clean VM, 8.12).
                self.view.append_answer(
                    _(
                        "Gloxi has no language model on this computer, so it cannot answer. "
                        "Restart Gloxi to be asked about downloading it again."
                    )
                )
            elif route.target == "local":
                # No program names: the person cannot act on them (VilnaOS #1094).
                self.view.show_error(
                    _(
                        "The local model is not ready. Wait a minute and send your message "
                        "again. If that does not help, restart the computer."
                    )
                )
            else:
                self.view.show_error(_("Cannot reach the cloud model."))
        except ModelLoading:
            self.view.show_error(
                _("The local model is still loading. Wait a minute and send your message again.")
            )
        except ContextFull:
            self.view.show_error(
                _("This conversation is too long for the model. Start a new conversation.")
            )
        except ModelError as exc:
            if route.target == "local":
                # llama-server's own words help nobody at the window (VilnaOS #1094).
                log.warning("the local model failed: %s", exc)
                self.view.show_error(
                    _(
                        "The local model could not answer. Send your message again. "
                        "If that does not help, restart the computer."
                    )
                )
            else:
                self.view.show_error(_("The model returned an error: {error}").format(error=exc))
        except NetworkRefused as exc:
            self.view.show_error(str(exc))
        except CloudNotAllowed:
            self.view.show_error(_("The cloud is turned off in the settings."))
        finally:
            self.view.finish_answer()
            self.busy = False
            self.view.set_busy(False)


class ModelSetupView(Protocol):
    """What ``ModelSetup`` needs from a window; calls may come from a worker."""

    def ask_model_download(self, text: str, answer: Callable[[bool], None]) -> None: ...
    def show_model_progress(self, text: str, fraction: float | None) -> None: ...
    def hide_model_progress(self) -> None: ...
    def show_error(self, text: str) -> None: ...
    def show_note(self, text: str) -> None: ...


class ModelSetup:
    """The bundled engine on start-up: ask before downloading, then start it."""

    def __init__(
        self,
        settings: Settings,
        view: ModelSetupView,
        *,
        runner: Runner = thread_runner,
        planner: Callable[..., Plan] = plan,
        fetch: Callable[..., object] = download,
        engine_type: Callable[..., Engine] = Engine,
        ram: Callable[[], int | None] = total_ram,
        measure: Callable[..., upgrade.SpeedResult] = upgrade.measure_speed,
        machine: Callable[..., upgrade.Machine] = upgrade.this_machine,
    ) -> None:
        self.settings = settings
        self.ram = ram
        self.measure = measure
        self.machine = machine
        self._offer: upgrade.Offer | None = None
        self.view = view
        self.runner = runner
        self.planner = planner
        self.fetch = fetch
        self.engine_type = engine_type
        self.engine: Engine | None = None
        self._plan: Plan | None = None
        self._cancel = threading.Event()
        self.declined = False
        # Called once the model runs: the window has it read the prompt and the
        # functions, so the first message does not wait for that (on 8 GB the
        # first word took 26-100 s after a cold start, VM check 2026-12-08).
        self.on_started: Callable[[], None] | None = None
        # True while the model answers or warms up: the speed test (about a minute
        # of the same processor) waits for it, so it does not slow a first question.
        self.model_busy: Callable[[], bool] | None = None

    def begin(self) -> None:
        self.runner(self._look)

    def _look(self) -> None:
        p = self.planner(self.settings.local.url, start_server=self.settings.start_server)
        self._plan = p
        if p.action == "download":
            self.view.ask_model_download(model_consent_text(p), self.answer)
        elif p.action == "start":
            self._start(p.model_path)

    def answer(self, yes: bool) -> None:
        if not yes:
            self.declined = True
            self.view.show_note(
                _(
                    "Not downloaded. Without the language model Gloxi cannot answer. "
                    "It will ask again next time."
                )
            )
            return
        self.declined = False
        self.runner(self._download)

    def cancel(self) -> None:
        self._cancel.set()

    def _download(self) -> None:
        p = self._plan
        self._cancel.clear()

        def progress(done: int, total: int) -> None:
            fraction = done / max(total, 1)
            text = _("Downloading the model: {percent}%").format(percent=int(fraction * 100))
            self.view.show_model_progress(text, fraction)

        try:
            path = self.fetch(p.model, p.folder, progress=progress, cancelled=self._cancel.is_set)
        except DownloadCancelled:
            self.view.hide_model_progress()
            self.view.show_note(_("The download was cancelled."))
            return
        except EngineError as exc:
            self.view.hide_model_progress()
            self.view.show_error(_("The model was not downloaded: {why}").format(why=exc))
            return
        self._start(path)

    def _start(self, model_path) -> None:
        text = _("Starting {name} on this computer…").format(name=model_name(model_path))
        self.view.show_model_progress(text, None)
        engine = self.engine_type(self._plan.binary, model_path, self.settings.local.url)
        try:
            engine.start()
        except EngineError as exc:
            self.view.show_error(_("The model could not be started: {why}").format(why=exc))
            return
        finally:
            self.view.hide_model_progress()
        self.engine = engine
        if self.on_started is not None:
            self.on_started()
        self._offer_large_model()

    # -- the larger model, once, after the speed test (gloxi.upgrade) ----------------

    def _offer_large_model(self) -> None:
        p = self._plan
        ram = self.ram()
        if upgrade.needs_test(p, ram):
            self._wait_until_model_idle()
            self.view.show_model_progress(
                _("Checking how fast this computer runs the model (about a minute)…"), None
            )
            try:
                upgrade.record_result(p.folder, self.measure(self.settings.local.url))
            except (httpx.HTTPError, ValueError, OSError):
                return
            finally:
                self.view.hide_model_progress()
        if p.folder is None or ram is None or ram < LARGE_MODEL_MIN_RAM:
            return
        self._offer = upgrade.should_offer(p.folder, self.machine(p.folder, ram))
        if self._offer is not None:
            self.view.ask_model_download(
                upgrade_consent_text(p.folder, self._offer.expected, self._offer.model),
                self.answer_large,
            )

    def _wait_until_model_idle(self, limit: float = 300.0) -> None:
        if self.model_busy is None:
            return
        time.sleep(1.0)  # the warm-up started by on_started takes the model first
        deadline = time.monotonic() + limit
        while self.model_busy() and time.monotonic() < deadline:
            time.sleep(2.0)

    def answer_large(self, yes: bool) -> None:
        offer = self._offer
        upgrade.record_answer(self._plan.folder, yes, offer.model if offer else None)
        if yes:
            self.runner(self._download_large)
        else:
            self.view.show_note(_("Gloxi keeps the current model and will not ask again."))

    def _download_large(self) -> None:
        folder = self._plan.folder
        self._cancel.clear()

        def progress(done: int, total: int) -> None:
            fraction = done / max(total, 1)
            text = _("Downloading the model: {percent}%").format(percent=int(fraction * 100))
            self.view.show_model_progress(text, fraction)

        try:
            model = self._offer.model if self._offer else LARGE_MODEL
            self.fetch(model, folder, progress=progress, cancelled=self._cancel.is_set)
        except DownloadCancelled:
            upgrade.record_answer_reset(folder)
            self.view.show_note(_("The download was cancelled."))
            return
        except EngineError as exc:
            upgrade.record_answer_reset(folder)
            self.view.show_error(_("The model was not downloaded: {why}").format(why=exc))
            return
        finally:
            self.view.hide_model_progress()
        self.view.show_note(_("The model is ready. Gloxi will use it from the next start."))

    def stop(self) -> None:
        self._cancel.set()
        if self.engine is not None:
            self.engine.stop()
            self.engine = None
