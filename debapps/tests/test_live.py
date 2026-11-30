# SPDX-License-Identifier: GPL-3.0-or-later
"""The whole way with a real distrobox, podman and network: install, menu,
command, update, remove. Slow (the first run downloads the image) and so off
unless VILNA_DEB_LIVE=1; VILNA_DEB_IMAGE picks another image.

    VILNA_DEB_LIVE=1 uv run pytest tests/test_live.py
"""

import os
import shutil
import subprocess

import pytest

from vilna_deb.container import Container, Runner
from vilna_deb.service import DebApps

pytestmark = pytest.mark.skipif(
    os.environ.get("VILNA_DEB_LIVE") != "1"
    or not shutil.which("distrobox")
    or not shutil.which("dpkg-deb"),
    reason="needs VILNA_DEB_LIVE=1, distrobox and dpkg-deb",
)

DESKTOP = """[Desktop Entry]
Type=Application
Name=Vilna Hello
Exec=vilna-hello
TryExec=vilna-hello
Icon=vilna-hello
Terminal=true
"""


def build(tmp_path):
    root = tmp_path / "pkg"
    (root / "DEBIAN").mkdir(parents=True)
    (root / "DEBIAN/control").write_text(
        "Package: vilna-hello\nVersion: 1.0-1\nArchitecture: all\n"
        "Maintainer: Vilna tests <tests@example.org>\nDepends: cowsay\n"
        "Description: Hello from a container\n A test program for vilna-deb.\n"
    )
    for rel, text, mode in (
        ("usr/bin/vilna-hello", "#!/bin/sh\n/usr/games/cowsay vilna\n", 0o755),
        ("usr/share/applications/vilna-hello.desktop", DESKTOP, 0o644),
        ("usr/share/icons/hicolor/scalable/apps/vilna-hello.svg", "<svg/>\n", 0o644),
    ):
        path = root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
        path.chmod(mode)
    deb = tmp_path / "vilna-hello_1.0-1_all.deb"
    subprocess.run(
        ["dpkg-deb", "--root-owner-group", "--build", str(root), str(deb)],
        check=True,
        capture_output=True,
    )
    return deb


def test_a_deb_goes_into_the_menu_runs_and_goes_away(tmp_path):
    home = os.path.expanduser("~")
    runner = Runner(home)
    box = Container(runner, name="vilna-deb-live-test")
    apps = DebApps(runner=runner, container=box)
    try:
        result = apps.install(apps.prepare(str(build(tmp_path))))
        assert result.launchers and result.commands == ["vilna-hello"]
        with open(result.launchers[0]) as fh:
            launcher = fh.read()
        assert "distrobox-enter -n vilna-deb-live-test -- vilna-hello" in launcher
        ran = subprocess.run(
            [os.path.join(home, ".local/bin/vilna-hello")],
            capture_output=True,
            text=True,
            timeout=300,
        )
        assert "vilna" in ran.stdout
        assert apps.update() == []
        apps.remove("vilna-hello", container_too=True)
        assert not os.path.exists(result.launchers[0]) and not box.exists()
    finally:
        if box.exists():
            box.delete()
