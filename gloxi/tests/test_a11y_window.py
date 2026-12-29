# SPDX-License-Identifier: GPL-3.0-or-later
"""What the chat window tells the screen reader about an answer (#775), a card and an error.

Needs Xvfb, dbus-run-session and PyGObject with GTK 4.14+ and libadwaita;
skipped without them.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent


def _have_gtk() -> bool:
    try:
        import gi

        gi.require_version("Gtk", "4.0")
        gi.require_version("Adw", "1")
    except (ImportError, ValueError):
        return False
    return True


pytestmark = pytest.mark.skipif(
    not all(shutil.which(p) for p in ("Xvfb", "dbus-run-session")) or not _have_gtk(),
    reason="needs Xvfb, dbus-run-session, GTK 4 and libadwaita",
)


@pytest.fixture(scope="module")
def tour(tmp_path_factory):
    tmp = tmp_path_factory.mktemp("window")
    tmp.chmod(0o700)
    display = f":{250 + os.getpid() % 100}"
    env = dict(
        os.environ,
        DISPLAY=display,
        GDK_BACKEND="x11",
        GSK_RENDERER="cairo",
        HOME=str(tmp),
        XDG_CONFIG_HOME=str(tmp),
        XDG_RUNTIME_DIR=str(tmp),
        LANGUAGE="en",
        PYTHONPATH=os.pathsep.join(p for p in sys.path if p),
    )
    env.pop("WAYLAND_DISPLAY", None)
    read, write = os.pipe()
    xvfb = subprocess.Popen(
        ["Xvfb", display, "-displayfd", str(write)],
        pass_fds=[write],
        stderr=subprocess.DEVNULL,
    )
    try:
        os.close(write)
        os.read(read, 16)  # written once the display takes connections
        done = subprocess.run(
            ["dbus-run-session", "--", sys.executable, str(HERE / "a11y_window_tour.py")],
            env=env,
            capture_output=True,
            text=True,
            check=True,
            timeout=120,
        )
        yield json.loads(done.stdout.splitlines()[-1])
    finally:
        os.close(read)
        xvfb.terminate()
        xvfb.wait(timeout=10)


def test_an_answer_is_said_once_and_whole_after_it_is_finished(tour):
    assert tour["while_streaming"] == []
    assert tour["said"] == ["Gloxi: It is sunny. Take a jacket."]


def test_cards_and_errors_are_said_with_sandros_warning(tour):
    warned, denied, error = tour["away"]
    assert "Suspicious content" in warned
    assert "asks to send your files away" in warned
    assert "Denied" in denied
    assert "Sandro did not allow it" in denied
    assert error == "The model did not answer."


def test_nothing_is_said_to_someone_who_is_not_waiting(tour):
    assert tour["unwanted"] == []


def test_the_kept_conversation_is_shown_but_not_said(tour):
    assert tour["replayed"] == []
    assert "First answer." in tour["bubbles"]
    assert "Second answer." in tour["bubbles"]
    assert "…" not in tour["bubbles"]
