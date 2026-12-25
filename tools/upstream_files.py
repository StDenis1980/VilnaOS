#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Check that the files OBS downloads for our packages are still there and unchanged.

    python3 tools/upstream_files.py

Reads obs/packages/*/_service. A Hugging Face address names a commit, so its
content cannot change: it is only asked whether the file is still there (the
models are gigabytes). Every other file is downloaded and its SHA-256
compared with the one ``verify_file`` pins. upstream-watch.yml runs this every
night; pull requests do not, so that a change on someone else's server does
not turn them red. The models Gloxi downloads are checked by
gloxi/tools/check_model.py and check_voice.py.

It is not named check_*.py: those read only tracked files, without the
network, and tools/test_hostile_checks.py runs each of them.
"""

from __future__ import annotations

import re
import sys
import tempfile
import time
import urllib.error
import urllib.request
from pathlib import Path
from urllib.parse import urlsplit

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "obs" / "tools"))

import fetch_sources  # noqa: E402

PINNED_REVISION = re.compile(r"/resolve/[0-9a-f]{40}/")


def exists(url: str) -> None:
    request = urllib.request.Request(url, method="HEAD")
    for wait in (60, 120, None):
        try:
            with urllib.request.urlopen(request, timeout=60):
                return
        except urllib.error.HTTPError as error:
            # 429: too many requests, which says nothing about the file.
            if error.code != 429 or wait is None:
                raise
            time.sleep(wait)


def check(url: str, filename: str, sha256: str, folder: Path) -> None:
    """Raise if the file is gone or is no longer the pinned one."""
    if urlsplit(url).hostname == "huggingface.co":
        if not PINNED_REVISION.search(url):
            raise ValueError("the address names a branch, not a commit")
        exists(url)
    else:
        fetch_sources.fetch(url, folder / filename, sha256, None)


def main(root: Path = ROOT) -> int:
    failed = 0
    for service in sorted(root.glob("obs/packages/*/_service")):
        downloads, sums = fetch_sources.services(service)
        for url, filename in downloads:
            with tempfile.TemporaryDirectory() as folder:
                try:
                    check(url, filename, sums[filename], Path(folder))
                except (OSError, ValueError, SystemExit) as error:
                    print(f"{service.parent.name}: {url}: {error}", file=sys.stderr)
                    failed = 1
                else:
                    print(f"{service.parent.name}: {filename}: ok")
    return failed


if __name__ == "__main__":
    sys.exit(main())
