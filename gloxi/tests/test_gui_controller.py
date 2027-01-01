# SPDX-License-Identifier: GPL-3.0-or-later
import httpx
import pytest
from fake_server import FakeLlamaServer
from helpers import make_conversation

from gloxi import ai_notice, llm
from gloxi.config import RouterPolicy
from gloxi.gui.controller import ChatController, cloud_status


class RecordingView:
    def __init__(self):
        self.events = []

    def show_user_message(self, text):
        self.events.append(("user", text))

    def start_answer(self, label):
        self.events.append(("start", label))

    def append_answer(self, piece):
        self.events.append(("piece", piece))

    def finish_answer(self):
        self.events.append(("finish",))

    def show_error(self, text):
        self.events.append(("error", text))

    def set_busy(self, busy):
        self.events.append(("busy", busy))

    def show_note(self, text):
        self.events.append(("note", text))

    def open_uri(self, url):
        self.events.append(("open", url))

    def launch_app(self, app_id):
        self.events.append(("launch", app_id))

    def answer(self):
        return "".join(e[1] for e in self.events if e[0] == "piece")

    def kinds(self):
        return [e[0] for e in self.events]


# Gloxi's first answer in a conversation starts by saying it is an AI (ADR 0033).
FIRST = ai_notice.notice("привіт") + "\n\n"  # the notice follows the language of the message


def sync(job):
    job()


def make(local, **kwargs):
    view = RecordingView()
    conv = make_conversation(local, **kwargs)
    return ChatController(conv, view, runner=sync), view, conv


def test_submit_streams_answer_in_order():
    ctl, view, conv = make(FakeLlamaServer("Привіт, я Gloxi."))
    assert ctl.submit("  привіт  ")
    assert view.events[:3] == [("busy", True), ("user", "привіт"), ("start", "On this computer")]
    assert view.answer() == FIRST + "Привіт, я Gloxi."
    assert view.kinds()[-2:] == ["finish", "busy"]
    assert view.events[-1] == ("busy", False)
    assert ctl.busy is False
    assert len(conv.history) == 2


def test_empty_and_busy_input_is_ignored():
    ctl, view, _ = make(FakeLlamaServer())
    assert not ctl.submit("   ")
    assert not ctl.submit("/cloud")
    ctl.busy = True
    assert not ctl.submit("привіт")
    assert view.events == []


def test_cloud_command_refused_when_cloud_off():
    ctl, view, _ = make(FakeLlamaServer())
    assert not ctl.submit("/cloud поясни")
    assert view.kinds() == ["error"]


def test_cloud_route_label_says_not_masked():
    cloud = FakeLlamaServer("хмара")
    ctl, view, _ = make(FakeLlamaServer(), cloud=cloud, policy=RouterPolicy(cloud_allowed=True))
    ctl.submit("/cloud поясни")
    assert ("start", "Cloud: api.example.eu, not masked") in view.events
    assert view.answer() == FIRST + "хмара"


def test_model_error_is_shown_and_busy_cleared():
    ctl, view, conv = make(FakeLlamaServer(status=500))
    ctl.submit("привіт")
    errors = [e for e in view.events if e[0] == "error"]
    assert errors and "could not answer" in errors[0][1]
    assert view.events[-1] == ("busy", False)
    assert conv.history == []


def test_a_model_still_loading_is_said_in_plain_words(monkeypatch):
    monkeypatch.setattr(llm, "LOADING_WAIT", 0.0)
    loading = httpx.MockTransport(
        lambda _: httpx.Response(503, json={"error": {"message": "Loading model"}})
    )
    ctl, view, conv = make(FakeLlamaServer())
    conv.router.local = llm.ChatClient(conv.router.local.endpoint, transport=loading)
    ctl.submit("привіт")
    error = next(e[1] for e in view.events if e[0] == "error")
    assert "loading" in error and "503" not in error


@pytest.mark.parametrize(
    ("body", "says"),
    [
        ({"message": "failed to decode"}, "could not answer"),
        (
            {"type": "exceed_context_size_error", "n_prompt_tokens": 9000, "n_ctx": 4096},
            "new conversation",
        ),
    ],
)
def test_a_failing_local_model_is_said_in_plain_words(body, says):
    failing = httpx.MockTransport(lambda _: httpx.Response(500, json={"error": body}))
    ctl, view, conv = make(FakeLlamaServer())
    conv.router.local = llm.ChatClient(conv.router.local.endpoint, transport=failing)
    ctl.submit("привіт")
    error = next(e[1] for e in view.events if e[0] == "error")
    assert says in error.lower() and "500" not in error


def test_cloud_status_text():
    _, _, conv = make(FakeLlamaServer())
    assert cloud_status(conv).startswith("Cloud off")
    _, _, conv = make(
        FakeLlamaServer(), cloud=FakeLlamaServer(), policy=RouterPolicy(cloud_allowed=True)
    )
    assert "NOT masked" in cloud_status(conv)


def test_cloud_status_when_masked():
    from gloxi.privacy import guard_factory

    on = RouterPolicy(cloud_allowed=True)
    _, _, conv = make(
        FakeLlamaServer(), cloud=FakeLlamaServer(), policy=on, guard_factory=guard_factory(on)
    )
    assert cloud_status(conv) == "Cloud on, private data is masked"


def test_tool_calls_are_shown_as_notes():
    import json

    from fake_server import ScriptedLlamaServer
    from helpers import LOCAL
    from test_tools import Connector, tools

    from gloxi.chat import Conversation
    from gloxi.llm import ChatClient
    from gloxi.router import Router

    call = [("files_read", json.dumps({"path": "/home/u/Documents/a", "reason": "r"}))]
    server = ScriptedLlamaServer(call, "Готово.")
    router = Router(ChatClient(LOCAL, transport=server.transport()), None, RouterPolicy())
    conv = Conversation(router, "SYS", tools=tools(Connector()))
    view = RecordingView()
    ctl = ChatController(conv, view, runner=sync)
    assert ctl.submit("прочитай a")
    assert ("note", "files: read /home/u/Documents/a (done)") in view.events
    assert view.answer() == FIRST + "Готово."


def test_backup_talk_in_the_window(tmp_path):
    from test_backup_intro import FakeSandro

    from gloxi.backup_intro import BackupIntro

    server = FakeLlamaServer()
    view = RecordingView()
    intro = BackupIntro(FakeSandro(), path=tmp_path / "intro.json")
    controller = ChatController(make_conversation(server), view, runner=sync, intro=intro)
    assert controller.offer_intro()
    assert "Shall I keep backups" in view.answer()
    assert controller.submit("2")  # "Later": goes to the talk, not to the model
    assert "ask once more" in view.answer()
    assert ("user", "2") in view.events
    assert not controller.offer_intro()  # not due any more
    assert controller.submit("/backup")  # but always on request
    assert view.answer().count("Shall I keep backups") == 2
    assert server.requests == []


def test_vpn_talk_after_the_backup_talk(tmp_path):
    from test_backup_intro import FakeSandro
    from test_vpn_intro import FakeSandro as FakeVpn

    from gloxi.backup_intro import BackupIntro
    from gloxi.vpn_intro import PROTON_APP, PROTON_SIGNUP, VpnIntro

    server = FakeLlamaServer()
    view = RecordingView()
    intro = BackupIntro(FakeSandro(), path=tmp_path / "intro.json")
    vpn = VpnIntro(FakeVpn(tunnels=(0, 1)), path=tmp_path / "vpn.json")
    controller = ChatController(make_conversation(server), view, runner=sync, intro=intro, vpn=vpn)
    assert controller.offer_intro()  # the first start: backups only
    assert "Shall I keep backups" in view.answer()
    assert "VPN" not in view.answer()
    assert controller.submit("2")
    assert controller.offer_intro()  # the next start: the VPN
    assert ("start", "Gloxi, VPN") in view.events
    assert controller.submit("2")  # a free Proton account
    assert ("open", PROTON_SIGNUP) in view.events
    assert ("launch", PROTON_APP) in view.events
    assert controller.submit("1")  # connected
    assert controller.submit("1")  # kill switch on
    assert "kill switch is on" in view.answer()
    assert not controller.offer_intro()  # nothing due any more
    assert controller.submit("/vpn")  # but always on request
    assert server.requests == []


def test_vpn_command_connects_a_vpn_that_is_set_up(tmp_path):
    from test_vpn_intro import FakeSandro as FakeVpn

    from gloxi.vpn_intro import VpnIntro

    server = FakeLlamaServer()
    view = RecordingView()
    sandro = FakeVpn(profiles={"home": False})
    vpn = VpnIntro(sandro, path=tmp_path / "vpn.json")
    controller = ChatController(make_conversation(server), view, runner=sync, vpn=vpn)
    # /vpn (also the start-screen hint and `gloxi-gtk --vpn`) lists the VPN first...
    assert controller.submit("/vpn")
    assert "home: not connected" in view.answer()
    assert controller.submit("1")
    # ...and the next line is the choice, not a question for the model
    assert sandro.profiles == {"home": True}
    assert "The VPN home is connected." in view.answer()
    assert server.requests == []


def test_a_vpn_chosen_in_the_installer_comes_before_the_backup_talk(tmp_path):
    from test_backup_intro import FakeSandro
    from test_vpn_intro import FakeSandro as FakeVpn

    from gloxi.backup_intro import BackupIntro
    from gloxi.vpn_intro import MULLVAD_APP, VpnIntro

    server = FakeLlamaServer()
    view = RecordingView()
    intro = BackupIntro(FakeSandro(), path=tmp_path / "intro.json")
    vpn = VpnIntro(FakeVpn(tunnels=(0, 1)), path=tmp_path / "vpn.json")
    vpn.path.write_text('{"status": "chosen", "choice": "mullvad"}')
    controller = ChatController(make_conversation(server), view, runner=sync, intro=intro, vpn=vpn)
    assert controller.offer_intro()  # the first start: the VPN chosen while installing
    assert ("launch", MULLVAD_APP) in view.events
    assert "Shall I keep backups" not in view.answer()
    assert controller.submit("1")  # connected
    assert controller.submit("2")  # no kill switch
    assert controller.offer_intro()  # the next start: backups
    assert "Shall I keep backups" in view.answer()
    assert server.requests == []


def test_vpn_talk_without_sandro():
    controller, view, _ = make(FakeLlamaServer())
    assert not controller.submit("/vpn")
    assert view.kinds() == ["error"]


def test_backup_talk_without_sandro():
    controller, view, _ = make(FakeLlamaServer())
    assert not controller.submit("/backup")
    assert view.kinds() == ["error"]


class SetupView:
    def __init__(self, yes):
        self.yes = yes
        self.events = []

    def ask_model_download(self, text, answer):
        self.events.append(("ask", text))
        answer(self.yes)

    def show_model_progress(self, text, fraction):
        self.events.append(("progress", text, fraction))

    def hide_model_progress(self):
        self.events.append(("hide",))

    def show_error(self, text):
        self.events.append(("error", text))

    def show_note(self, text):
        self.events.append(("note", text))


class StubEngine:
    def __init__(self, binary, model_path, url):
        self.model_path = model_path
        self.running = False

    def start(self):
        self.running = True

    def stop(self):
        self.running = False


def _setup(tmp_path, yes, fetched):
    from dataclasses import replace

    from gloxi.config import load_settings
    from gloxi.engine import DEFAULT_MODEL, Plan
    from gloxi.gui.controller import ModelSetup

    view = SetupView(yes)
    p = Plan("download", model=DEFAULT_MODEL, binary="/bin/llama-server", folder=tmp_path)

    def fetch(model, folder, progress, cancelled):
        fetched.append(model.filename)
        progress(model.size // 2, model.size)
        return folder / model.filename

    settings = replace(load_settings(tmp_path / "none.toml", env={}), start_server=True)
    setup = ModelSetup(
        settings,
        view,
        runner=lambda job: job(),
        planner=lambda url, **kw: p,
        fetch=fetch,
        engine_type=StubEngine,
        ram=lambda: None,
    )
    return setup, view


def test_model_setup_asks_and_respects_no(tmp_path):
    fetched = []
    setup, view = _setup(tmp_path, False, fetched)
    setup.begin()
    assert view.events[0][0] == "ask" and "Qwen3 4B" in view.events[0][1]
    assert fetched == [] and setup.engine is None
    assert view.events[-1][0] == "note"


def test_model_setup_downloads_after_yes_and_starts(tmp_path):
    fetched = []
    setup, view = _setup(tmp_path, True, fetched)
    setup.begin()
    assert fetched == ["Qwen3-4B-Q4_K_M.gguf"]
    assert ("progress", "Downloading the model: 50%", 0.5) in view.events
    assert setup.engine is not None and setup.engine.running
    assert view.events[-1] == ("hide",)
    setup.stop()
    assert setup.engine is None


def test_a_cancelled_download_is_a_note_and_not_an_error(tmp_path):
    from gloxi.engine import DownloadCancelled

    setup, view = _setup(tmp_path, True, [])

    def cancelled(*args, **kw):
        raise DownloadCancelled("the download was cancelled")

    setup.fetch = cancelled
    setup.begin()
    assert view.events[-1] == ("note", "The download was cancelled.")
    assert not [e for e in view.events if e[0] == "error"]


def test_model_is_warmed_as_soon_as_it_runs_and_not_when_declined(tmp_path):
    warmed = []
    setup, _view = _setup(tmp_path, True, [])
    setup.on_started = lambda: warmed.append(setup.engine.running)
    setup.begin()
    assert warmed == [True]  # the engine already runs when the warm-up is asked
    setup, _view = _setup(tmp_path, False, [])
    setup.on_started = lambda: warmed.append("declined")
    setup.begin()
    assert warmed == [True]


def test_model_switcher_choices():
    from gloxi.gui.controller import current_choice, model_choices

    _, _, conv = make(FakeLlamaServer())
    choices = model_choices(conv.router)
    assert [c.mode for c in choices] == ["local"]  # the cloud is off: nothing to switch to
    assert current_choice(conv.router) == "local"

    _, _, conv = make(
        FakeLlamaServer(), cloud=FakeLlamaServer(), policy=RouterPolicy(cloud_allowed=True)
    )
    choices = model_choices(conv.router)
    assert [c.mode for c in choices] == ["auto", "local", "cloud"]
    assert "NOT masked" in choices[-1].detail
    assert current_choice(conv.router) == "auto"
    conv.router.set_mode("cloud")
    assert current_choice(conv.router) == "cloud"


def test_feedback_talk_in_the_window():
    from gloxi.feedback import FeedbackTalk

    view = RecordingView()
    talk = FeedbackTalk(system_lines=lambda: ["System: Test OS"], latest_crash=lambda: None)
    server = FakeLlamaServer()
    controller = ChatController(make_conversation(server), view, runner=sync, feedback=talk)
    assert controller.report_problem()
    for answer in ("1", "Gloxi froze", "-", "2", "1"):
        assert controller.submit(answer)
    assert server.requests == []  # the model never saw any of it
    opened = [e[1] for e in view.events if e[0] == "open"]
    assert len(opened) == 1 and "Gloxi+froze" in opened[0]
    assert view.events[-1] == ("busy", False)


def test_feedback_phrase_starts_the_talk_and_cancel_opens_nothing():
    from gloxi.feedback import FeedbackTalk

    view = RecordingView()
    talk = FeedbackTalk(system_lines=lambda: [], latest_crash=lambda: None)
    server = FakeLlamaServer()
    controller = ChatController(make_conversation(server), view, runner=sync, feedback=talk)
    assert controller.submit("Повідом про помилку")
    assert talk.active
    assert controller.submit("/cancel")
    assert not talk.active
    assert server.requests == []
    assert not [e for e in view.events if e[0] == "open"]


def test_a_new_conversation_has_the_model_read_the_prompt_in_advance():
    server = FakeLlamaServer("ok")
    controller, _view, conv = make(server)
    controller.submit("привіт")
    controller.reset()
    assert conv.history == []
    warm = server.requests[-1]
    assert warm["max_tokens"] == 1 and warm["messages"] == [conv.messages()[0]]


def _cloud_texts(server):
    return [m["content"] for m in server.requests[-1]["messages"] if m["role"] != "system"]


def test_switch_to_cloud_keeps_earlier_messages_until_the_person_decides():
    cloud = FakeLlamaServer("хмара")
    ctl, _view, conv = make(
        FakeLlamaServer("тут"), cloud=cloud, policy=RouterPolicy(cloud_allowed=True)
    )
    ctl.set_mode("local")
    assert ctl.submit("перше питання")
    assert ctl.held_back() == 0
    assert ctl.set_mode("cloud")
    assert ctl.held_back() == 2  # the question and the answer stay here
    assert ctl.submit("друге питання")
    assert _cloud_texts(cloud) == ["друге питання"]
    ctl.share_history(True)
    assert ctl.held_back() == 0
    assert ctl.submit("третє питання")
    assert "перше питання" in _cloud_texts(cloud)


def test_no_question_when_nothing_stayed_local():
    ctl, _view, conv = make(
        FakeLlamaServer("тут"), cloud=FakeLlamaServer(), policy=RouterPolicy(cloud_allowed=True)
    )
    ctl.set_mode("local")
    assert ctl.set_mode("cloud") and ctl.held_back() == 0  # empty conversation
    assert ctl.submit("в хмару")
    ctl.set_mode("local")
    assert ctl.submit("тут")
    assert ctl.set_mode("cloud") and ctl.held_back() == 0  # the cloud has seen it already
    conv.reset()
    assert conv.cloud_from == 0 and not conv.sent_to_cloud


def test_model_setup_remembers_the_no(tmp_path):
    setup, _view = _setup(tmp_path, False, [])
    assert setup.declined is False
    setup.begin()
    assert setup.declined is True


def test_without_a_model_the_answer_says_why_after_a_no():
    import httpx

    class Down(FakeLlamaServer):
        def _handle(self, request):
            raise httpx.ConnectError("refused", request=request)

    ctl, view, _ = make(Down())
    ctl.submit("hola")
    assert [e for e in view.events if e[0] == "error"]
    assert "no language model" not in view.answer()
    ctl.model_declined = lambda: True
    ctl.submit("hola")
    # Said in the chat itself, not in a toast that disappears.
    assert "no language model" in view.answer()


def test_the_speed_test_waits_until_the_model_is_idle(tmp_path, monkeypatch):
    from gloxi import upgrade

    busy = [True, True, False]
    seen = []
    setup, _view = _setup(tmp_path, True, [])
    monkeypatch.setattr("gloxi.gui.controller.time.sleep", lambda s: seen.append(s))
    setup.model_busy = lambda: busy.pop(0) if busy else False
    monkeypatch.setattr(upgrade, "needs_test", lambda p, ram: True)
    monkeypatch.setattr(setup, "measure", lambda url: (_ for _ in ()).throw(ValueError("x")))
    setup.begin()
    assert busy == []  # it asked until the model was free, then ran the test


class WarmingView(RecordingView):
    def show_warming(self, on):
        self.events.append(("warming", on))


def _controller_with_warmup(seconds, monkeypatch):
    import time

    view = WarmingView()
    conv = make_conversation(FakeLlamaServer("ok"))
    monkeypatch.setattr(conv, "warm", lambda: time.sleep(seconds))
    controller = ChatController(conv, view, runner=sync)
    monkeypatch.setattr(ChatController, "WARMING_NOTICE_AFTER", 0.05)
    return controller, view


def test_a_long_warm_up_is_announced_and_the_notice_goes_away(monkeypatch):
    controller, view = _controller_with_warmup(0.3, monkeypatch)
    controller.warm()
    assert [e for e in view.events if e[0] == "warming"] == [("warming", True), ("warming", False)]


def test_a_quick_warm_up_shows_nothing(monkeypatch):
    controller, view = _controller_with_warmup(0, monkeypatch)
    controller.warm()
    assert "warming" not in view.kinds()


class PlaceView(RecordingView):
    def mark_place(self, place):
        self.events.append(("place", place))


def test_each_answer_says_where_it_is_thought():
    from gloxi import where

    local, cloud = FakeLlamaServer(), FakeLlamaServer("хмара")
    view = PlaceView()
    conv = make_conversation(local, cloud=cloud, policy=RouterPolicy(cloud_allowed=True))
    ChatController(conv, view, runner=lambda f: f()).submit("привіт")
    assert ("place", "local") in view.events
    view = PlaceView()
    conv = make_conversation(local, cloud=cloud, policy=RouterPolicy(cloud_allowed=True))
    ChatController(conv, view, runner=lambda f: f()).submit("/cloud поясни")
    kind = "masked" if conv.router.masks_cloud else "cloud"
    assert ("place", kind) in view.events
    assert kind in where.PLACES
    # the place comes right after the caption, before any word of the answer
    names = [e[0] for e in view.events]
    assert names.index("start") < names.index("place") < names.index("piece")


def test_the_models_status_line_goes_to_a_view_that_shows_it_and_not_into_the_answer():
    class StatusView(RecordingView):
        def show_status(self, text):
            self.events.append(("status", text))

    view = StatusView()
    conv = make_conversation(FakeLlamaServer())
    ChatController(conv, view, runner=sync)
    conv.on_status("Calculating…")
    conv.on_status(None)
    assert [e for e in view.events if e[0] == "status"] == [
        ("status", "Calculating…"),
        ("status", None),
    ]
    assert view.answer() == ""
    # A view without the method is left alone.
    plain = RecordingView()
    other = make_conversation(FakeLlamaServer())
    ChatController(other, plain, runner=sync)
    other.on_status("Calculating…")
    assert plain.events == []
