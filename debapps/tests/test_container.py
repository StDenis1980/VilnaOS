# SPDX-License-Identifier: GPL-3.0-or-later
from helpers import FakeRunner

from vilna_deb.container import Container, Result


def test_removing_the_container_also_removes_its_debian_image():
    # The image stayed behind (248 MB) after the last program went (VM, 1.12.2026).
    runner = FakeRunner()
    Container(runner, image="docker.io/library/debian:trixie", container_manager="podman").delete()
    assert runner.calls[-1] == ["podman", "image", "rm", "docker.io/library/debian:trixie"]


def test_the_image_stays_when_the_container_could_not_be_removed():
    class Refusing(FakeRunner):
        def run(self, argv, on_line=None):
            self.calls.append(list(argv))
            return Result(1, "busy")

    runner = Refusing()
    Container(runner, container_manager="podman").delete()
    assert all("image" not in call for call in runner.calls)
