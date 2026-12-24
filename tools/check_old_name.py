#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""The security layer is Sandro; its old name Herkos stays only where it must.

Until December 2026 Sandro was called Herkos (docs/adr/README.md). Every
tracked text file is searched for ``herkos`` in any case; a hit is an error
unless the file is in ``ALLOWED`` (with the reason) or is a ``.changes``
file, whose old entries are history and are not rewritten.

Run: python3 tools/check_old_name.py
Exit code: 0 all good, 1 the old name was found, 2 git could not list the files.
"""

from __future__ import annotations

import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
OLD = re.compile("herkos", re.IGNORECASE)

# path -> why the old name must stay there.
ALLOWED: dict[str, str] = {
    "docs/adr/README.md": "the note that tells readers the old name",
    "obs/packages/sandro/sandro.spec": "Provides/Obsoletes of the old packages",
    "sandro/systemd/sandro-migrate": "moves /var/lib/herkos once",
    "sandro/systemd/sandro-migrate.service": "runs only while /var/lib/herkos exists",
    "sandro/src/sandro/config.py": "renames a person's old herkos folders once",
    "gloxi/src/gloxi/sandro_local.py": "renames the old Gloxi Flatpak folder once",
    "image/tests/unit-sandbox-check.sh": "makes an old /var/lib/herkos to test sandro-migrate",
    "tools/check_old_name.py": "this check",
    "tools/test_check_old_name.py": "its tests",
    "tools/check_site_terms.py": "forbids the old name on the site",
    "tools/test_check_site_terms.py": "its tests",
    "tools/test_model_card.py": "checks the AI card never uses the old name",
    "sandro/tests/test_old_name.py": "tests of the folder rename",
    "gloxi/tests/test_sandro_local.py": "tests of the folder rename",
}


def problems(files: dict[str, str]) -> list[str]:
    """``path: line N: ...`` for each line with the old name outside ``ALLOWED``."""
    found = []
    for path, text in sorted(files.items()):
        if path in ALLOWED or path.endswith(".changes"):
            continue
        for number, line in enumerate(text.splitlines(), start=1):
            if OLD.search(line):
                found.append(f"{path}: line {number}: the old name Herkos; write Sandro")
    return found


def tracked_texts(root: Path = ROOT) -> dict[str, str]:
    names = subprocess.run(
        ["git", "ls-files", "-z"], cwd=root, check=True, capture_output=True
    ).stdout.split(b"\0")
    texts = {}
    for raw in names:
        if not raw:
            continue
        path = raw.decode("utf-8", errors="replace")
        try:
            data = (root / path).read_bytes()
        except OSError:
            continue
        if b"\0" in data[:8192]:
            continue  # a binary file (.mo, a sound, a picture)
        texts[path] = data.decode("utf-8", errors="replace")
    return texts


def main() -> int:
    try:
        texts = tracked_texts(ROOT)
    except (OSError, subprocess.CalledProcessError) as err:
        print(f"cannot list files with git ls-files: {err}", file=sys.stderr)
        return 2
    found = problems(texts)
    for line in found:
        print(line)
    print(f"{len(found)} error(s)")
    return 1 if found else 0


if __name__ == "__main__":
    sys.exit(main())
