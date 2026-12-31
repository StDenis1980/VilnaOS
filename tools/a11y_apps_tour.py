#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Vilna's windows as the screen reader sees them: one JSON line per screen.

    python3 tools/a11y_apps_tour.py APP OUT.jsonl DIR

``APP`` is one of ``TOURS``. Run by ``test_a11y_windows.py`` inside a display
and an accessibility bus of its own, with made-up data: nothing reads the
computer it runs on. ``tools/a11y_audit.py`` (a process of its own) reads the
AT-SPI tree. The installer and Sandro's windows have live tests of their own
(``installer/tests``, ``sandro/tests``).

A new window or dialog gets a screen here (``test_a11y_windows.py`` asks).
"""

from __future__ import annotations

import json
import os
import select
import subprocess
import sys
import time
from collections.abc import Callable
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
AUDIT = ROOT / "tools" / "a11y_audit.py"
for part in (
    "gloxi/src",
    "sandro/src",
    "privacy-gateway/src",
    "backup/src",
    "cloudfolders/src",
    "cloudfolders/tests",
    "debapps/src",
    "reports/feedback/src",
    "erase/src",
    "pdfsearch/src",
    "welcome/src",
):
    sys.path.append(str(ROOT / part))

import gi  # noqa: E402

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, GLib, Gtk  # noqa: E402


def spin(seconds: float = 0.8) -> None:
    context = GLib.MainContext.default()
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        context.iteration(False)
        time.sleep(0.005)


class Tour:
    def __init__(self, out: Path, tmp: Path, program: str) -> None:
        self.out, self.tmp = out, tmp
        self.program = program  # the name on the accessibility bus
        self.lines: list[str] = []
        self.auditor: subprocess.Popen | None = None

    def record(self, screen: str) -> None:
        """What is on the bus now, under the name ``screen``."""
        spin()
        for _ in range(3):
            result = self._ask()
            if "error" not in result:
                break
            # The auditor keeps the list of programs it saw first: start again.
            self._stop()
            spin()
        result["screen"] = screen
        self.lines.append(json.dumps(result, ensure_ascii=False))

    def _ask(self) -> dict:
        if self.auditor is None:
            self.auditor = subprocess.Popen(
                [sys.executable, str(AUDIT), self.program],
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                text=True,
            )
        proc = self.auditor
        assert proc.stdin is not None and proc.stdout is not None
        proc.stdin.write("audit\n")
        proc.stdin.flush()
        context = GLib.MainContext.default()
        end = time.monotonic() + 60
        while time.monotonic() < end:
            ready, _w, _x = select.select([proc.stdout], [], [], 0.005)
            if ready:
                return json.loads(proc.stdout.readline())
            context.iteration(False)  # the window answers the auditor meanwhile
        raise TimeoutError("the auditor did not answer")

    def _stop(self) -> None:
        if self.auditor is not None:
            self.auditor.terminate()
            self.auditor.wait(timeout=10)
            self.auditor = None

    def dialog(
        self, screen: str, window: Gtk.Window, open_it: Callable[[], object]
    ) -> None:
        """Open a dialog of ``window``, read it, close it."""
        open_it()
        spin()
        shown = window.get_visible_dialog()
        assert shown is not None, f"{screen}: no dialog"
        self.record(screen)
        shown.force_close()
        spin(0.3)

    def done(self) -> None:
        self.out.write_text("\n".join(self.lines) + "\n", encoding="utf-8")
        self._stop()


def application() -> Adw.Application:
    app = Adw.Application()
    app.register(None)
    return app


def gloxi(tour: Tour) -> None:
    from gloxi.gui import window as chat
    from gloxi.gui.controller import ChatController
    from gloxi.gui.memory_import_dialog import MemoryImportDialog
    from gloxi.memory import Memory
    from gloxi.programs import Hidden, Program

    app = application()
    win = chat.ChatWindow(app, None, service=Path("/nonexistent"))
    assert not isinstance(win.controller, ChatController)
    win.present()
    spin(1.0)
    tour.record("chat")
    win.start_answer("Gloxi")
    win.append_answer("It is sunny. Take a jacket.")
    win.finish_answer()
    tour.record("chat:answer")
    for name, button in (("panel", win.panel_button), ("model", win.model_switch)):
        if button.get_visible() and button.get_popover() is not None:
            button.popup()
            tour.record(f"menu:{name}")
            button.popdown()

    class NoStore(Memory):
        def __init__(self) -> None:  # two facts, nothing on disk
            pass

        def facts(self) -> list[str]:
            return ["I live in Valencia", "I like tea"]

    from gloxi.gui import memory_dialog, search_dialog

    memory = memory_dialog.MemoryDialog(win, NoStore())
    tour.dialog("memory", win, memory.present)
    bring = MemoryImportDialog(win, NoStore(), lambda: None)

    def pasted() -> None:
        bring.present()
        bring.text.get_buffer().set_text("- I have a dog\n- I write in Ukrainian\n")
        bring._show_pasted()

    tour.dialog("memory:import", win, pasted)
    search_dialog.search_access.saved = lambda: ("", "")
    tour.dialog("web search", win, search_dialog.SearchDialog(win).present)
    chat.allowed_folders = lambda: [tour.tmp]
    tour.dialog("folders", win, win._on_folders)
    listed = [
        Program("notes", "Notes", True, True, (Hidden("delete", ("suspicious",)),))
    ]
    tour.dialog("programs", win, lambda: win._show_programs(listed))
    tour.dialog(
        "model download", win, lambda: win.ask_model_download("2 GB", lambda _a: None)
    )
    tour.dialog(
        "voice download", win, lambda: win.ask_voice_download("1 GB", lambda _a: None)
    )
    dictation(tour, app)


def dictation(tour: Tour, app: Adw.Application) -> None:
    """The dictation window (gui/dictation.py), with no microphone and no model."""
    from gloxi.gui.dictation import Dictation

    class Ears:
        lang = "en"
        downloading = listening = False
        recognizer = None

        def __init__(self, view, **_options) -> None:
            self.view = view

        def press_microphone(self) -> None:
            self.listening = not self.listening
            self.view.set_listening(self.listening)
            if not self.listening:
                self.view.put_dictation("Buy milk on Friday.", False)

        def abandon(self) -> None:
            self.listening = False

    app.chat_voice = None
    dictate = Dictation(app, available=True, controller=Ears)
    dictate.trigger()
    spin(1.0)
    tour.record("dictation")
    window = dictate.window
    dictate.trigger()  # the second press ends the phrase
    spin()
    tour.record("dictation:text")
    # Without the keyboard it must not say "copied"; the button says how.
    if not window.copied:
        assert window.copy_button.get_visible()
        window.copy_button.emit("clicked")
    spin()
    assert window.copied
    read = []
    window.get_clipboard().read_text_async(
        None, lambda board, result: read.append(board.read_text_finish(result))
    )
    spin()
    assert read == ["Buy milk on Friday."], read
    window.close()
    spin(0.3)
    assert dictate.window is None
    dictate.release_hold()


def backup(tour: Tour) -> None:
    from vilna_backup import devices, gui
    from vilna_backup.settings import Settings

    class FakeBackup:
        settings = Settings()

        def overview(self) -> dict:
            return {"groups": []}

        def status(self) -> dict:
            return {
                "enabled": True,
                "preset": "documents",
                "schedule": "daily",
                "destination": "disk: /run/media/disk/vilna",
                "last_backup": {"ok": True, "time": "2026-01-01T10:00:00+00:00"},
            }

        def snapshots(self) -> list:
            return [
                {"id": "ab12cd34", "time": "2026-01-01T10:00:00+00:00", "bytes": 1000}
            ]

    devices.list_devices = lambda _b: [
        {
            "id": "1",
            "kind": "device",
            "name": "laptop",
            "added": None,
            "this_device": True,
        },
        {
            "id": "2",
            "kind": "device",
            "name": "old",
            "added": None,
            "this_device": False,
        },
    ]
    win = gui.BackupWindow(application(), FakeBackup())
    win.present()
    tour.record("setup")
    win.setup.place.server.check.set_active(True)
    tour.record("setup:server")
    win.show_sheet("AAAA-BBBB-CCCC-DDDD-EEEE-FFFF-GGGG-HHHH")
    tour.record("sheet")
    win.show_recover()
    tour.record("recover")
    win.show_status()
    tour.record("status")
    tour.dialog("restore offer", win, win.after_recover)


def cloudfolders(tour: Tour) -> None:
    from conftest import FakeRunner
    from vilna_cloudfolders import gui
    from vilna_cloudfolders.service import CloudFolders, Result

    app = application()
    empty = gui.CloudWindow(app, CloudFolders(run=FakeRunner()))
    empty.present()
    tour.record("not connected")
    empty.destroy()
    runner = FakeRunner()
    runner.answers["lsjson"] = Result(0, '[{"Name": "Documents"}, {"Name": "Photos"}]')
    cf = CloudFolders(run=runner)
    cf.add_account("onedrive")
    win = gui.CloudWindow(app, cf)
    win.present()
    spin(1.0)
    tour.record("account")
    tour.dialog("clear cache", win, lambda: win._clear_cache("onedrive"))
    tour.dialog("sign-in address", win, lambda: _in_background(win._ask_response))


def _in_background(work: Callable[[], object]) -> None:
    import threading

    threading.Thread(target=work, daemon=True).start()


def feedback(tour: Tour) -> None:
    from vilna_feedback import texts, window

    report = {"id": "r1", "state": "waiting", "program": "nautilus", "what": "Files"}

    class FakeReportd:
        def system(self) -> str:
            return "Vilna 0.1"

        def status(self) -> dict:
            return {"consent": "ask"}

        def reports(self) -> list:
            return [report, {**report, "id": "r2", "state": "sent", "status": "known"}]

        def show(self, _report_id: str) -> dict:
            return {**report, "text": "stack"}

    win = window.FeedbackWindow(application(), FakeReportd(), texts.Texts("en"))
    win.present()
    win.reply.set_active(True)
    win.preview.set_expanded(True)
    tour.record("feedback")
    win.show_reports()
    spin(1.0)
    tour.record("reports")
    tour.dialog("report", win, lambda: win.view_report("r1"))
    tour.dialog("conversation", win, win.show_conversation)


def debapps(tour: Tour) -> None:
    from vilna_deb import debfile, service, window

    package = debfile.Package(
        "demo", "1.0", "amd64", "A demo program", "", "A maker", "", "utils", 100, "", "",
        False, (),
    )  # fmt: skip
    prepared = service.Prepared(
        package,
        tour.tmp / "demo.deb",
        "demo.deb",
        "0" * 64,
        1000,
        [],
        None,
        None,
        True,
        None,
    )

    class Flow(window.InstallFlow):
        def start(self) -> None:  # the pages are shown one by one below
            self.working("Reading the package…")

    flow = Flow(str(tour.tmp / "demo.deb"))
    flow.app.register(None)
    flow._activate(flow.app)
    flow.ask(prepared)
    tour.record("ask")
    # After the question, as for a person: GTK 4.14 does not put the window on
    # the bus while the spinner page is the first thing it ever showed here.
    flow.working("Installing…")
    tour.record("working")
    flow.finished(service.Installed("demo", "Demo", "1.0", launchers=["demo.desktop"]))
    tour.record("installed")
    flow.failed(window.OpError("Something went wrong.", "a log line"))
    tour.record("failed")
    flow.win.destroy()

    remove = window.RemoveFlow("demo")
    remove.apps.installed = lambda: {"demo": {"title": "Demo"}}
    remove.app = flow.app
    remove._activate(flow.app)
    tour.record("remove")


def erase(tour: Tour) -> None:
    from vilna_erase import gui, messages
    from vilna_erase.plan import NOT_ENCRYPTED, Plan, Volume

    app = application()
    refused = gui.Window(app, Plan(blockers=(NOT_ENCRYPTED,)), [])
    refused.present()
    tour.record("cannot erase")
    refused.destroy()
    plan = Plan(
        erase=(Volume("/dev/sda2", 500_000_000_000, "crypto_LUKS"),),
        keep=(Volume("/dev/sdb1", 64_000_000_000, "vfat"),),
    )
    win = gui.Window(app, plan, ["Olena"])
    win.present()
    tour.record("erase")
    # What the window says when the password was not given: nothing is run.
    win._done(messages._(messages.CANCELLED))
    tour.record("erase:cancelled")


def pdfsearch(tour: Tour) -> None:
    from pathlib import Path

    from vilna_pdf_search import core, gui

    os.environ["XDG_CONFIG_HOME"] = str(tour.tmp / "config")
    app = application()
    win = gui.Window(app, [Path("/tmp/scan 1.jpg"), Path("/tmp/scan 2.jpg")])
    win.present()
    tour.record("choose")
    made = core.Result(Path("/tmp/scan 1 (searchable).pdf"), pages=2, blank=1)
    win.finished([(made, made.warning())])
    tour.record("done")
    win.stopped = True
    win.finished([])
    tour.record("cancelled")


def welcome(tour: Tour) -> None:
    from vilna_welcome import cards, gui

    app = application()
    win = gui.Window(app)
    win.present()
    for number in range(len(cards.CARDS)):
        win.show_card(number)
        tour.record(f"card {number + 1}")


def comfort(tour: Tour) -> None:
    from vilna_welcome import comfort as settings
    from vilna_welcome import comfort_gui

    class Memory:  # never the settings of the computer
        def __init__(self) -> None:
            self.own: dict = {}

        def get(self, schema, key):
            value = next(
                k.value for k in settings.KEYS if (k.schema, k.key) == (schema, key)
            )
            start = "" if isinstance(value, str) else type(value)(0)
            return self.own.get((schema, key), start)

        def user(self, schema, key):
            return self.own.get((schema, key))

        def set(self, schema, key, value):
            self.own[(schema, key)] = value

        def reset(self, schema, key):
            self.own.pop((schema, key), None)

    os.environ["XDG_STATE_HOME"] = str(tour.tmp / "state")
    app = application()
    win = comfort_gui.Window(app, Memory())
    win.present()
    tour.record("off")
    win.switch.set_active(True)
    tour.record("on")


TOURS = {
    f.__name__: f
    for f in (gloxi, backup, cloudfolders, feedback, debapps, erase, pdfsearch, welcome, comfort)
}


# The registry must run before the first window, or the first screen is missed.
ACTIVATE_REGISTRY = """
import gi
gi.require_version("Atspi", "2.0")
from gi.repository import Atspi
Atspi.get_desktop(0).get_child_count()
"""


def main() -> int:
    name, out, tmp = sys.argv[1], Path(sys.argv[2]), Path(sys.argv[3])
    subprocess.run([sys.executable, "-c", ACTIVATE_REGISTRY], check=True, timeout=30)
    GLib.set_prgname(f"vilna-a11y-{name}")
    Adw.init()
    tour = Tour(out, tmp, GLib.get_prgname())
    TOURS[name](tour)
    tour.done()
    return 0


if __name__ == "__main__":
    sys.exit(main())
