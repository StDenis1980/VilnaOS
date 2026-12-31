#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Which packages of obs/packages a pull request has to build in CI (issue #820).

    git -c core.quotepath=off diff --name-only --no-renames BASE HEAD | changed_packages.py [--all]

Prints two lines for $GITHUB_ENV:

    BUILD_PACKAGES=gloxi python-vilna-privacy-gateway
    FULL_BUILD=false

A package is built when a file that goes into it changed (its folder in
obs/packages or a folder of its source tarball, obs_sync.TARBALLS), when
it needs a changed package to build, or when one of those needs it to
build. A change to how packages are made (the tools, a spec, the images,
the project, the workflow) builds everything, and only then are the image
descriptions checked: they need every RPM. Pushes to main build everything
(--all).

The job runs only for the paths that obs.yml lists: a new source folder of a
package has to be listed there too (tools/test_changed_packages.py).
"""

from __future__ import annotations

import argparse
import re
import sys
from collections.abc import Iterable

import obs_sync

# A change here can change any package, or what the images need: how the job
# runs (.github/scripts), and the licence texts that package folders link to.
EVERYTHING = (
    "obs/tools/",
    "obs/images/",
    "obs/project/",
    "obs/ci-rpmlintrc",
    ".github/workflows/obs.yml",
    ".github/scripts/",
    "LICENSES/",
)


def sources(name: str) -> tuple[list[str], set[str]]:
    """The folders and the single files of the repository that go into a package."""
    folders = [f"obs/packages/{name}/"]
    files: set[str] = set()
    spec = obs_sync.TARBALLS.get(name)
    if spec:
        folders.append(f"{spec.folder}/")
        folders += [f"{folder}/" for folder, _ in spec.extra_folders]
        files.update(path for path, _ in spec.extra)
        if spec.cargo:
            folders.append(spec.cargo.rsplit("/", 1)[0] + "/")
    return folders, files


def build_needs(names: list[str]) -> dict[str, set[str]]:
    """For each package, the packages of ours that its spec has in BuildRequires."""
    needs: dict[str, set[str]] = {}
    for name in names:
        spec = obs_sync.PACKAGES / name / f"{name}.spec"
        text = spec.read_text(encoding="utf-8") if spec.is_file() else ""
        lines = "\n".join(line for line in text.splitlines() if line.startswith("BuildRequires:"))
        needs[name] = set()
        for other in names:
            # A python-* package is asked for as %{python_module x} or python3-x.
            short = other.removeprefix("python-")
            word = other if short == other else rf"(?:python_module |python3-){short}"
            if other != name and re.search(rf"(?<![\w-]){word}(?![\w-])", lines):
                needs[name].add(other)
    return needs


def closure(start: set[str], edges: dict[str, set[str]]) -> set[str]:
    found = set(start)
    todo = list(start)
    while todo:
        for name in edges.get(todo.pop(), set()) - found:
            found.add(name)
            todo.append(name)
    return found


def select(changed: Iterable[str]) -> tuple[list[str], bool]:
    """The packages to build for these changed files, and whether that is a full build."""
    names = obs_sync.package_names()
    changed = [path for path in changed if path]
    if any(path.startswith(EVERYTHING) or path.endswith(".spec") for path in changed):
        return names, True
    touched = set()
    for name in names:
        folders, files = sources(name)
        if any(path in files or path.startswith(tuple(folders)) for path in changed):
            touched.add(name)
    needs = build_needs(names)
    needed_by = {name: {n for n in names if name in needs[n]} for name in names}
    # First everything that builds on a changed package, then what all of those need.
    chosen = closure(closure(touched, needed_by), needs)
    return sorted(chosen), False


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--all", action="store_true", help="build everything")
    args = p.parse_args(argv)
    if args.all:
        names, full = obs_sync.package_names(), True
    else:
        names, full = select(sys.stdin.read().splitlines())
    print(f"BUILD_PACKAGES={' '.join(names)}")
    print(f"FULL_BUILD={'true' if full else 'false'}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
