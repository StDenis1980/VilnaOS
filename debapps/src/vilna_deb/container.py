# SPDX-License-Identifier: GPL-3.0-or-later
"""The hidden Debian container where .deb programs live (distrobox).

One container per person, ``vilna-debian``, made by distrobox from the
official Debian image the first time a .deb is opened. distrobox shares the
person's home folder, Wayland, sound and the GPU with it, so a program there
works like one installed on the computer, outside the Flatpak sandbox. Vilna
itself stays untouched: nothing is written to the read-only system, and
removing the container removes every trace but the person's own files.

Every command goes through a :class:`Runner`, so the tests replace it and
nothing here needs distrobox to be tested.
"""

from __future__ import annotations

import contextlib
import os
import shutil
import subprocess
from collections.abc import Callable, Sequence
from dataclasses import dataclass

NAME = "vilna-debian"
# Debian's own image on Docker Hub (the "debian" official image), the
# current stable release by name: a new stable release is a decision of
# Vilna, not something that happens by itself (docs/adr/0034-deb-apps.md).
IMAGE = "docker.io/library/debian:trixie"

APT_ENV = ("DEBIAN_FRONTEND=noninteractive", "NEEDRESTART_MODE=a")
APT_OPTIONS = (
    "-y",
    "-o",
    "Dpkg::Options::=--force-confdef",
    "-o",
    "Dpkg::Options::=--force-confold",
    "-o",
    "APT::Get::allow-downgrades=false",
)

Line = Callable[[str], None]


@dataclass(frozen=True)
class Result:
    code: int
    out: str = ""

    @property
    def ok(self) -> bool:
        return self.code == 0


class Runner:
    """Runs a command; output lines go to ``on_line`` as they come."""

    def __init__(self, cwd: str | None = None) -> None:
        self.cwd = cwd or os.path.expanduser("~")
        self.current: subprocess.Popen | None = None

    def run(self, argv: Sequence[str], on_line: Line | None = None) -> Result:
        try:
            proc = subprocess.Popen(
                list(argv),
                cwd=self.cwd,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                start_new_session=True,
            )
        except OSError as e:
            return Result(127, str(e))
        self.current = proc
        lines: list[str] = []
        assert proc.stdout is not None
        for raw in proc.stdout:
            line = raw.decode("utf-8", "replace").rstrip("\n")
            lines.append(line)
            if on_line is not None:
                on_line(line)
        code = proc.wait()
        self.current = None
        return Result(code, "\n".join(lines[-2000:]))

    def capture(self, argv: Sequence[str], limit: int) -> tuple[int, bytes]:
        """stdout as bytes (stderr dropped), at most ``limit`` bytes."""
        try:
            proc = subprocess.Popen(
                list(argv),
                cwd=self.cwd,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                start_new_session=True,
            )
        except OSError:
            return 127, b""
        assert proc.stdout is not None
        data = proc.stdout.read(limit + 1)
        if len(data) > limit:
            proc.kill()
            proc.wait()
            return 1, b""
        return proc.wait(), data

    def stop(self) -> None:
        """Stops the command that runs now (the window was closed)."""
        proc = self.current
        if proc is not None and proc.poll() is None:
            with contextlib.suppress(OSError):
                os.killpg(proc.pid, 15)


def manager(which: Callable[[str], str | None] = shutil.which) -> str:
    """The container program distrobox uses: podman on Vilna."""
    chosen = os.environ.get("DBX_CONTAINER_MANAGER")
    if chosen in ("podman", "docker"):
        return chosen
    return "podman" if which("podman") else "docker"


class Container:
    def __init__(
        self,
        runner: Runner,
        name: str = NAME,
        image: str | None = None,
        container_manager: str | None = None,
    ) -> None:
        self.runner = runner
        self.name = name
        self.image = image or os.environ.get("VILNA_DEB_IMAGE") or IMAGE
        self.manager = container_manager or manager()

    # --- the container itself ---------------------------------------------

    def exists(self) -> bool:
        argv = [self.manager, "container", "inspect", "--format", "{{.Name}}", self.name]
        return self.runner.run(argv).ok

    def create(self, on_line: Line | None = None) -> Result:
        done = self.runner.run(
            [
                "distrobox",
                "create",
                "--yes",
                "--no-entry",
                "--name",
                self.name,
                "--image",
                self.image,
            ],
            on_line,
        )
        if not done.ok:
            return done
        # The first enter sets the container up (users, sudo, the host's
        # integration) and downloads most of the ~300 MB.
        return self.enter(["true"], on_line)

    def delete(self, on_line: Line | None = None) -> Result:
        done = self.runner.run(["distrobox", "rm", "--force", self.name], on_line)
        if done.ok:
            # The Debian image (~250 MB) is of no use without the container.
            # The manager keeps it while another container still uses it.
            self.runner.run([self.manager, "image", "rm", self.image])
        return done

    # --- inside it ----------------------------------------------------------

    def enter_argv(self, command: Sequence[str]) -> list[str]:
        return ["distrobox", "enter", "--name", self.name, "--no-tty", "--", *command]

    def enter(self, command: Sequence[str], on_line: Line | None = None) -> Result:
        return self.runner.run(self.enter_argv(command), on_line)

    def apt(self, args: Sequence[str], on_line: Line | None = None) -> Result:
        return self.enter(["sudo", "env", *APT_ENV, "apt-get", *APT_OPTIONS, *args], on_line)

    def repair(self, on_line: Line | None = None) -> Result:
        """Finishes an installation that was stopped half way."""
        return self.enter(
            ["sudo", "env", *APT_ENV, "dpkg", "--configure", "-a", "--force-confold"], on_line
        )

    def install(self, deb: str, on_line: Line | None = None) -> Result:
        self.repair(on_line)
        refreshed = self.apt(["update"], on_line)
        if not refreshed.ok:
            return refreshed
        return self.apt(["install", deb], on_line)

    def upgrade(self, on_line: Line | None = None) -> Result:
        self.repair(on_line)
        refreshed = self.apt(["update"], on_line)
        if not refreshed.ok:
            return refreshed
        return self.apt(["full-upgrade"], on_line)

    def purge(self, package: str, on_line: Line | None = None) -> Result:
        done = self.apt(["purge", package], on_line)
        if done.ok:
            self.apt(["autoremove", "--purge"], on_line)
        return done

    def version(self, package: str) -> str | None:
        done = self.enter(["dpkg-query", "-W", "-f", "${Version}", package])
        value = done.out.strip().splitlines()[-1:] if done.ok else []
        return value[0] if value else None

    def files(self, package: str) -> list[str]:
        done = self.enter(["dpkg-query", "-L", package])
        if not done.ok:
            return []
        return [line for line in done.out.splitlines() if line.startswith("/")]

    def sources(self) -> set[str]:
        """The places apt downloads from, one line each (``deb`` and ``URIs:``)."""
        done = self.enter(
            [
                "grep",
                "-rhsE",
                r"^[[:space:]]*(deb[[:space:]]|URIs:)",
                "/etc/apt/sources.list",
                "/etc/apt/sources.list.d",
            ]
        )
        lines = (line.strip() for line in done.out.splitlines())
        return {line for line in lines if line.startswith(("deb ", "deb\t", "URIs:"))}

    def tar(self, paths: Sequence[str], limit: int) -> bytes | None:
        """A tar archive of these files of the container (symlinks followed)."""
        rel = [p.lstrip("/") for p in paths]
        if not rel:
            return b""
        code, data = self.runner.capture(
            self.enter_argv(["tar", "-chf", "-", "--no-recursion", "-C", "/", "--", *rel]),
            limit,
        )
        # tar exits 1 when a file changed while it was read, 2 on a missing
        # one: what was read is still a valid archive of the others.
        return data if code in (0, 1, 2) and data else None
