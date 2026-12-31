# SPDX-License-Identifier: GPL-3.0-or-later
"""Every control of every window has a name for the screen reader.

Two checks. The first needs nothing: every source file that makes a window or
a dialog must be listed in ``CHECKED`` with the live test that reads it, so a
new window cannot go in unread. The second opens the windows that
``a11y_apps_tour.py`` knows, each on a display and an accessibility bus of its
own, and reads the AT-SPI tree as Orca does.

The live part needs Xvfb, dbus-run-session, at-spi2-core and PyGObject with
GTK 4, libadwaita and Atspi; skipped without them, unless
``VILNA_A11Y_REQUIRED`` is set (CI), so that a skip there is a failure.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
TOUR = ROOT / "tools" / "a11y_apps_tour.py"

OWN = "tools/test_a11y_windows.py"
INSTALLER = "installer/tests/test_a11y_live.py"
SANDRO = "sandro/tests/test_a11y_live.py"
CHECKED = {
    "backup/src/vilna_backup/gui.py": OWN,
    "cloudfolders/src/vilna_cloudfolders/gui.py": OWN,
    "debapps/src/vilna_deb/window.py": OWN,
    "erase/src/vilna_erase/gui.py": OWN,
    "pdfsearch/src/vilna_pdf_search/gui.py": OWN,
    "gloxi/src/gloxi/gui/dictation.py": OWN,
    "gloxi/src/gloxi/gui/memory_dialog.py": OWN,
    "gloxi/src/gloxi/gui/memory_import_dialog.py": OWN,
    "gloxi/src/gloxi/gui/search_dialog.py": OWN,
    "gloxi/src/gloxi/gui/window.py": OWN,
    "installer/src/vilna_installer/chat.py": INSTALLER,
    "installer/src/vilna_installer/confirm_window.py": INSTALLER,
    "installer/src/vilna_installer/install_window.py": INSTALLER,
    "installer/src/vilna_installer/welcome.py": INSTALLER,
    "installer/src/vilna_installer/wizard_window.py": INSTALLER,
    "reports/feedback/src/vilna_feedback/window.py": OWN,
    "sandro/src/sandro/dialog.py": SANDRO,
    "sandro/src/sandro/permissions_window.py": SANDRO,
    "welcome/src/vilna_welcome/comfort_gui.py": OWN,
    "welcome/src/vilna_welcome/gui.py": OWN,
}
MAKES_A_WINDOW = re.compile(
    r"\b(?:Adw\.(?:Application|Preferences)?Window|Gtk\.(?:Application)?Window|"
    r"Adw\.(?:Alert|Preferences|Message|About)?Dialog|Gtk\.(?:Message)?Dialog)\b"
    r"(?=(?:\.new\w*)?\(|\):)"
)


def window_files() -> set[str]:
    listed = subprocess.run(
        ["git", "ls-files", "*.py"],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=True,
    ).stdout.split()
    return {
        name
        for name in listed
        if "/src/" in name
        and MAKES_A_WINDOW.search((ROOT / name).read_text(encoding="utf-8"))
    }


def test_every_window_is_read_by_a_test():
    found = window_files()
    assert found - set(CHECKED) == set(), (
        "a window with no screen reader check: add a screen to tools/a11y_apps_tour.py "
        "and list the file in CHECKED"
    )
    assert set(CHECKED) - found == set(), (
        "in CHECKED but has no window now: take it out"
    )


# --- the live part ------------------------------------------------------------

REQUIRED = bool(os.environ.get("VILNA_A11Y_REQUIRED"))
SCREENS = {
    "gloxi": (
        "chat", "chat:answer", "memory", "memory:import", "web search", "folders",
        "programs", "model download", "voice download", "dictation", "dictation:text",
    ),
    "backup": ("setup", "setup:server", "sheet", "recover", "status", "restore offer"),
    "cloudfolders": ("not connected", "account", "clear cache", "sign-in address"),
    "feedback": ("feedback", "reports", "report", "conversation"),
    "debapps": ("working", "ask", "installed", "failed", "remove"),
    "erase": ("cannot erase", "erase", "erase:cancelled"),
    "pdfsearch": ("choose", "done", "cancelled"),
    "welcome": ("card 1", "card 2", "card 3", "card 4"),
    "comfort": ("off", "on"),
}  # fmt: skip


def _missing() -> str:
    for program in ("Xvfb", "dbus-run-session"):
        if not shutil.which(program):
            return program
    try:
        import gi

        gi.require_version("Gtk", "4.0")
        gi.require_version("Adw", "1")
        gi.require_version("Atspi", "2.0")
        from gi.repository import Adw, Atspi, Gtk  # noqa: F401
    except (ImportError, ValueError, AttributeError) as e:
        return str(e)
    return ""


def _adw_version() -> tuple[int, int]:
    from gi.repository import Adw

    return Adw.get_major_version(), Adw.get_minor_version()


def library_fault(screen: str, problem: str) -> bool:
    """libadwaita before 1.7 gives the «×» of its own toast no name; Vilna ships a newer one."""
    return (
        screen == "restore offer"
        and _adw_version() < (1, 7)
        and problem == "no name: push button:'' < panel:'' < panel:''"
    )


@pytest.fixture(scope="module", params=sorted(SCREENS))
def app(request, tmp_path_factory):
    missing = _missing()
    if missing:
        if REQUIRED:
            pytest.fail(f"the screen reader check cannot run: {missing}")
        pytest.skip(
            f"needs Xvfb, dbus-run-session, GTK 4, libadwaita and Atspi: {missing}"
        )
    name = request.param
    tmp = tmp_path_factory.mktemp(name)
    tmp.chmod(0o700)
    env = dict(
        os.environ,
        GDK_BACKEND="x11",
        GSK_RENDERER="cairo",
        GTK_A11Y="atspi",
        HOME=str(tmp),
        XDG_CONFIG_HOME=str(tmp / "config"),
        XDG_STATE_HOME=str(tmp / "state"),
        XDG_DATA_HOME=str(tmp / "data"),
        XDG_RUNTIME_DIR=str(tmp),
        LANGUAGE="en",
    )
    env.pop("WAYLAND_DISPLAY", None)
    read, write = os.pipe()
    xvfb = subprocess.Popen(
        ["Xvfb", "-displayfd", str(write), "-screen", "0", "1400x950x24"],
        pass_fds=[write],
        stderr=subprocess.DEVNULL,
    )
    try:
        os.close(write)
        # Xvfb picks a free display and writes its number once it takes connections.
        env["DISPLAY"] = f":{os.read(read, 16).decode().strip()}"
        out = tmp / "screens.jsonl"
        done = subprocess.run(
            [
                "dbus-run-session",
                "--",
                sys.executable,
                str(TOUR),
                name,
                str(out),
                str(tmp),
            ],
            env=env,
            capture_output=True,
            text=True,
            timeout=300,
        )
        assert done.returncode == 0, done.stderr[-4000:]
        lines = [
            json.loads(line) for line in out.read_text(encoding="utf-8").splitlines()
        ]
        yield name, {line["screen"]: line for line in lines}
    finally:
        os.close(read)
        xvfb.terminate()
        xvfb.wait(timeout=10)


def test_every_screen_was_read(app):
    name, screens = app
    assert set(SCREENS[name]) <= set(screens)
    unread = {s: r["error"] for s, r in screens.items() if "error" in r}
    assert unread == {}
    for screen, result in screens.items():
        assert any(n["focusable"] for n in result["nodes"]), (
            f"{screen}: nothing to act on"
        )


def test_every_control_has_a_name(app):
    _name, screens = app
    problems = {
        screen: left
        for screen, result in screens.items()
        if (
            left := [
                p for p in result.get("problems", []) if not library_fault(screen, p)
            ]
        )
    }
    assert problems == {}


if __name__ == "__main__":
    sys.exit(pytest.main([__file__, "-v", "-rs"]))
