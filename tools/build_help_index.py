#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Build the deterministic Vilna help index JSON for Gloxi (and the Flatpak).

The index is the people-facing Markdown of this checkout plus the site pages
for people, already split into passages. A running Gloxi loads the packaged
file and does not need a checkout of the repo.

    python3 tools/build_help_index.py                 # write the packaged file
    python3 tools/build_help_index.py --out FILE.json
    python3 tools/build_help_index.py --check         # rebuild and compare
    python3 tools/build_help_index.py --root PATH

``--check`` rebuilds the index from ``--root`` and checks it the way
``tools/sbom.py --check`` checks a built document: integrity first, then
that the packaged file is byte-for-byte the canonical JSON. Exit 0 when
both agree, 1 when the file is stale or unsound, 2 for a bad call.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "gloxi" / "src"))

from gloxi.helpdocs import (  # noqa: E402
    INDEX_RESOURCE,
    check_document,
    chunks_to_json,
    collect_chunks,
    render_index,
)

DEFAULT_OUT = INDEX_RESOURCE


def parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        description="Build the packaged Vilna help index for Gloxi.",
    )
    p.add_argument(
        "--root",
        type=Path,
        default=ROOT,
        help="checkout of VilnaOS (default: the repo that contains this tool)",
    )
    p.add_argument(
        "--out",
        type=Path,
        default=None,
        help="write the index here (default: the packaged file next to helpdocs)",
    )
    p.add_argument(
        "--check",
        action="store_true",
        help="rebuild and check the packaged file (CI)",
    )
    return p


def packaged_path() -> Path:
    return DEFAULT_OUT


def main(argv: list[str] | None = None) -> int:
    try:
        args = parser().parse_args(argv)
    except SystemExit as stop:
        return 0 if stop.code == 0 else 2
    root = args.root
    if not root.is_dir():
        print(f"--root {root}: not a directory", file=sys.stderr)
        return 2
    chunks = collect_chunks(root)
    document = chunks_to_json(chunks)
    problems = check_document(document)
    rendered = render_index(document)
    target = args.out if args.out is not None else packaged_path()
    if problems:
        for problem in problems:
            print(problem, file=sys.stderr)
        print(
            f"help index not written: {len(problems)} errors, {len(chunks)} passages",
            file=sys.stderr,
        )
        return 1
    if args.check:
        try:
            existing = target.read_text(encoding="utf-8")
        except OSError as err:
            print(f"cannot read {target}: {err}", file=sys.stderr)
            return 1
        try:
            existing_doc = json.loads(existing)
        except json.JSONDecodeError as err:
            print(f"{target}: not JSON: {err}", file=sys.stderr)
            return 1
        existing_problems = check_document(existing_doc)
        for problem in existing_problems:
            print(f"{target}: {problem}", file=sys.stderr)
        if existing_problems:
            print(f"help index unsound: {len(existing_problems)} errors", file=sys.stderr)
            return 1
        if existing != rendered and render_index(existing_doc) != rendered:
            print(
                f"{target} is stale: rebuild with: "
                "cd gloxi && uv run python ../tools/build_help_index.py",
                file=sys.stderr,
            )
            return 1
        if existing != rendered:
            # Same passages, different whitespace or key order: still stale.
            print(
                f"{target} is stale: rebuild with: "
                "cd gloxi && uv run python ../tools/build_help_index.py",
                file=sys.stderr,
            )
            return 1
        print(
            f"help index ok: {len(chunks)} passages, {len(rendered)} bytes",
            file=sys.stderr,
        )
        return 0
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(rendered, encoding="utf-8", newline="\n")
    except OSError as err:
        print(f"cannot write {target}: {err}", file=sys.stderr)
        return 2
    print(f"wrote {target} ({len(chunks)} passages, {len(rendered)} bytes)", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
