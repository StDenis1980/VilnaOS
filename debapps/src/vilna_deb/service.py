# SPDX-License-Identifier: GPL-3.0-or-later
"""Installing, updating and removing .deb programs: the steps in order.

The window and the command line both call :class:`DebApps`; it never asks
anything itself. Asking is the caller's job and comes first: the window
shows the facts of :meth:`DebApps.prepare` and installs only after a real
press of "Install" (docs/adr/0034-deb-apps.md).
"""

from __future__ import annotations

import contextlib
import os
import re
import shutil
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import urlsplit

from vilna_deb import alternatives, checks, debfile, export, state
from vilna_deb.container import Container, Runner
from vilna_deb.i18n import N_

# (step, output line): a step is an English msgid and its arguments, translated
# where it is shown; a line is the output of apt, as it is.
Step = tuple[str, dict[str, str]]
Progress = Callable[[Step | None, str | None], None]
URL = re.compile(r"\bhttps?://[^\s\]]+")


class OpError(Exception):
    def __init__(self, msgid: str, log: str = "", **args: object) -> None:
        super().__init__(msgid.format(**args) if args else msgid)
        self.msgid = msgid
        self.args_ = args
        self.log = log


@dataclass
class Prepared:
    package: debfile.Package
    path: Path  # the copy in the cache that will be installed
    original: str
    sha256: str
    size: int
    findings: list[checks.Finding]
    suggestion: alternatives.Suggestion | None
    in_vilna: str | None
    first_time: bool  # the container does not exist yet
    installed_version: str | None  # this package is installed already


@dataclass
class Installed:
    name: str
    title: str
    version: str
    launchers: list[str] = field(default_factory=list)
    commands: list[str] = field(default_factory=list)
    services: list[str] = field(default_factory=list)
    update_hosts: list[str] = field(default_factory=list)


def _hosts(lines: set[str]) -> list[str]:
    out = set()
    for line in lines:
        for url in URL.findall(line):
            host = urlsplit(url).hostname
            if host:
                out.add(host)
    return sorted(out)


def _quiet(_step: Step | None, _line: str | None) -> None:
    return None


class DebApps:
    def __init__(
        self,
        runner: Runner | None = None,
        container: Container | None = None,
        env: dict[str, str] | None = None,
        machine: str | None = None,
        flatpak_roots: list[Path] | None = None,
    ) -> None:
        self.env = dict(os.environ) if env is None else env
        self.runner = runner or Runner(self.env.get("HOME"))
        self.container = container or Container(self.runner)
        self.records = state.Records(state.data_dir(self.env), state.state_dir(self.env))
        self.places = export.Places.of_home(self.env)
        self.cache = state.cache_dir(self.env)
        self.machine = machine
        self.flatpak_roots = flatpak_roots

    # --- before asking ------------------------------------------------------

    def prepare(self, path: str) -> Prepared:
        """Copies the file into Vilna's cache and reads it there.

        The copy is what gets installed, so what the person saw is what is
        installed, even if the downloaded file changes in between.
        """
        source = Path(path)
        try:
            size = source.stat().st_size
        except OSError:
            raise OpError(N_("The file cannot be read.")) from None
        if not source.is_file():
            raise OpError(N_("The file cannot be read."))
        if size > debfile.MAX_PACKAGE:
            raise OpError(N_("The package is too big."))
        free = shutil.disk_usage(self.cache.parent if self.cache.parent.exists() else "/").free
        if free < size * 2 + 512 * 1024 * 1024:
            raise OpError(N_("There is not enough free space on the disk."))
        self.cache.mkdir(parents=True, exist_ok=True)
        tmp = self.cache / f".incoming-{os.getpid()}.deb"
        try:
            shutil.copyfile(source, tmp)
            digest = debfile.sha256(tmp)
            target = self.cache / f"{digest}.deb"
            os.replace(tmp, target)
        except OSError:
            with contextlib.suppress(OSError):
                tmp.unlink()
            raise OpError(N_("The file cannot be read.")) from None
        try:
            package = debfile.read(target)
        except debfile.DebError as e:
            with contextlib.suppress(OSError):
                target.unlink()
            raise OpError(e.msgid, **e.args_) from None
        first = not self.container.exists()
        return Prepared(
            package=package,
            path=target,
            original=source.name,
            sha256=digest,
            size=size,
            findings=checks.review(package, self.machine),
            suggestion=alternatives.suggest(package.name, self.flatpak_roots, self.machine),
            in_vilna=alternatives.in_vilna(package.name),
            first_time=first,
            installed_version=None if first else self.container.version(package.name),
        )

    def discard(self, prepared: Prepared) -> None:
        with contextlib.suppress(OSError):
            prepared.path.unlink()

    # --- changes -------------------------------------------------------------

    def _ensure_container(self, progress: Progress) -> None:
        if self.container.exists():
            return
        progress((N_("Preparing Debian. The first time this downloads about 300 MB."), {}), None)
        done = self.container.create(lambda line: progress(None, line))
        if not done.ok:
            raise OpError(N_("Debian could not be prepared."), done.out)

    def install(self, prepared: Prepared, progress: Progress = _quiet) -> Installed:
        if checks.blocked(prepared.findings):
            raise OpError(N_("This package cannot be installed on Vilna."))
        with self.records.locked() as mine:
            if not mine:
                raise OpError(N_("Another program is being installed. Try again when it is done."))
            try:
                return self._install(prepared, progress)
            finally:
                self.discard(prepared)

    def _install(self, prepared: Prepared, progress: Progress) -> Installed:
        pkg = prepared.package
        self._ensure_container(progress)
        before = self.container.sources()
        progress((N_("Installing {name}…"), {"name": pkg.title}), None)
        done = self.container.install(str(prepared.path), lambda line: progress(None, line))
        if not done.ok:
            self.records.log("install-failed", package=pkg.name, sha256=prepared.sha256)
            raise OpError(N_("{name} could not be installed."), done.out, name=pkg.title)
        progress((N_("Adding {name} to the menu…"), {"name": pkg.title}), None)
        records = self.records.load()
        old = records.get(pkg.name, {})
        result = self._export(pkg.name, old.get("files", []))
        hosts = sorted(set(_hosts(self.container.sources() - before)) | set(old.get("hosts", [])))
        version = self.container.version(pkg.name) or pkg.version
        records[pkg.name] = {
            "title": pkg.title,
            "version": version,
            "sha256": prepared.sha256,
            "file": prepared.original,
            "installed": state.now(),
            "files": result.files,
            "launchers": result.visible,
            "commands": result.commands,
            "services": result.services,
            "hosts": hosts,
        }
        self.records.save(records)
        self.records.log(
            "installed", package=pkg.name, version=version, sha256=prepared.sha256, hosts=hosts
        )
        self._refresh_menu()
        return Installed(
            name=pkg.name,
            title=pkg.title,
            version=version,
            launchers=result.visible,
            commands=result.commands,
            services=result.services,
            update_hosts=hosts,
        )

    def _export(self, package: str, previous: list[str]) -> export.Exported:
        files = self.container.files(package)
        return export.export(
            package,
            files,
            lambda paths: self.container.tar(paths, export.MAX_ARCHIVE),
            self.places,
            self.container.name,
            previous,
        )

    def _refresh_menu(self) -> None:
        apps = self.places.data / "applications"
        if shutil.which("update-desktop-database") and apps.is_dir():
            self.runner.run(["update-desktop-database", "-q", str(apps)])
        icons = self.places.data / "icons" / "hicolor"
        if shutil.which("gtk4-update-icon-cache") and (icons / "index.theme").is_file():
            self.runner.run(["gtk4-update-icon-cache", "-q", "-t", str(icons)])

    def installed(self) -> dict[str, dict]:
        return self.records.load()

    def update(self, progress: Progress = _quiet) -> list[str]:
        """Updates everything in the container; returns the packages that changed."""
        records = self.records.load()
        if not records or not self.container.exists():
            return []
        with self.records.locked() as mine:
            if not mine:
                raise OpError(N_("Another program is being installed. Try again when it is done."))
            progress((N_("Updating programs from .deb files…"), {}), None)
            done = self.container.upgrade(lambda line: progress(None, line))
            if not done.ok:
                self.records.log("update-failed")
                raise OpError(N_("The programs could not be updated."), done.out)
            changed = []
            for name, record in sorted(records.items()):
                version = self.container.version(name)
                if version is None:
                    continue  # removed by hand inside the container
                result = self._export(name, record.get("files", []))
                record.update(
                    files=result.files,
                    launchers=result.visible,
                    commands=result.commands,
                    services=result.services,
                )
                if version != record.get("version"):
                    changed.append(name)
                    record["version"] = version
                    record["updated"] = state.now()
            self.records.save(records)
            self.records.log("updated", changed=changed)
            self._refresh_menu()
            return changed

    def remove(self, name: str, progress: Progress = _quiet, container_too: bool = False) -> None:
        records = self.records.load()
        record = records.get(name)
        if record is None:
            raise OpError(N_("This program was not installed from a .deb file."))
        with self.records.locked() as mine:
            if not mine:
                raise OpError(N_("Another program is being installed. Try again when it is done."))
            title = record.get("title", name)
            progress((N_("Removing {name}…"), {"name": title}), None)
            if self.container.exists():
                done = self.container.purge(name, lambda line: progress(None, line))
                if not done.ok and self.container.version(name) is not None:
                    raise OpError(N_("{name} could not be removed."), done.out, name=title)
            for path in record.get("files", []):
                export.remove_file(Path(path))
            del records[name]
            self.records.save(records)
            self.records.log("removed", package=name)
            if container_too and not records:
                self._delete_container(progress)
            self._refresh_menu()

    def _delete_container(self, progress: Progress) -> None:
        progress((N_("Removing the Debian container…"), {}), None)
        done = self.container.delete(lambda line: progress(None, line))
        if not done.ok:
            raise OpError(N_("The Debian container could not be removed."), done.out)
        self.records.log("container-removed")

    def reset(self, progress: Progress = _quiet) -> None:
        """Removes every program and the container itself."""
        for name in list(self.records.load()):
            self.remove(name, progress)
        with self.records.locked() as mine:
            if not mine:
                raise OpError(N_("Another program is being installed. Try again when it is done."))
            if self.container.exists():
                self._delete_container(progress)
