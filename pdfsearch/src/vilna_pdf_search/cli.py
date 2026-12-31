# SPDX-License-Identifier: GPL-3.0-or-later
"""``vilna-pdf-search [--lang uk] FILE...``: the same action from a terminal."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from vilna_pdf_search import core
from vilna_pdf_search.i18n import _


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="vilna-pdf-search",
        description=_("Make a searchable PDF from scans and photos. The originals stay."),
    )
    parser.add_argument(
        "--lang",
        choices=list(core.DOCUMENT_LANGUAGES),
        default=core.default_language(),
        help=_("the language of the document"),
    )
    parser.add_argument("files", nargs="+", type=Path, metavar="FILE")
    args = parser.parse_args(argv)
    try:
        documents = core.documents(args.files)
    except core.Failed as problem:
        print(problem.message(), file=sys.stderr)
        return 1
    status = 0
    for files in documents:
        try:
            result = core.Job(files, args.lang).run()
        except core.Failed as problem:
            print(f"{files[0]}: {problem.message()}", file=sys.stderr)
            status = 1
            continue
        except KeyboardInterrupt:
            return 130
        print(result.path)
        if result.warning():
            print(result.warning(), file=sys.stderr)
    return status
