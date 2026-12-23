#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Check that a pull request names its task: an issue of this repository.

The description needs a line that starts with "Задача:", "Task:", "Closes",
"Fixes", "Resolves" or "Refs" and names "#N" or the issue's address, and at
least one N named there has to be an issue (not a pull request).

Reads PR_BODY, GITHUB_REPOSITORY and GITHUB_TOKEN. Exit code: 0 good, 1 not.
Not named check_*.py: those read the files of the tree (test_hostile_checks).
"""

from __future__ import annotations

import json
import os
import re
import sys
import urllib.error
import urllib.request

LINE = re.compile(
    r"^[ \t>*_-]*(?:задач[аі]|tasks?|closes|fixes|resolves|refs)\b(.*)$",
    re.IGNORECASE | re.MULTILINE,
)
COMMENT = re.compile(r"<!--.*?-->", re.DOTALL)


def task_numbers(body: str, repository: str) -> list[int]:
    """The numbers named on the task lines; other repositories do not count."""
    reference = re.compile(
        rf"(?<![\w/])#(\d{{1,9}})\b|github\.com/{re.escape(repository)}/issues/(\d{{1,9}})\b",
        re.IGNORECASE,
    )
    numbers: list[int] = []
    for line in LINE.findall(COMMENT.sub("", body)):
        for short, full in reference.findall(line):
            number = int(short or full)
            if number not in numbers:
                numbers.append(number)
    return numbers


def is_issue(number: int, repository: str, token: str) -> bool:
    request = urllib.request.Request(
        f"https://api.github.com/repos/{repository}/issues/{number}",
        headers={"Accept": "application/vnd.github+json", "User-Agent": "vilna-ci"},
    )
    if token:
        request.add_header("Authorization", f"Bearer {token}")
    try:
        with urllib.request.urlopen(request, timeout=30) as response:
            return "pull_request" not in json.load(response)
    except urllib.error.HTTPError as error:
        if error.code in (404, 410):
            return False
        raise


def main() -> int:
    repository = os.environ.get("GITHUB_REPOSITORY", "StDenis1980/VilnaOS")
    token = os.environ.get("GITHUB_TOKEN", "")
    numbers = task_numbers(os.environ.get("PR_BODY", ""), repository)
    for number in numbers[:20]:
        if is_issue(number, repository, token):
            print(f"Task: #{number}")
            return 0
    print(
        "::error::У описі PR немає задачі з дошки. Додайте рядок «Задача: #N», "
        "де N — issue цього репозиторію (docs/tracker.md)."
    )
    return 1


if __name__ == "__main__":
    sys.exit(main())
