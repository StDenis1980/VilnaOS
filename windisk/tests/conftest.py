# SPDX-License-Identifier: GPL-3.0-or-later
"""A fake Windows disk in a temporary folder.

A real NTFS disk with OneDrive placeholders cannot be made in CI, so the
Windows attributes come from a table instead of ``system.ntfs_attrib_be``, and
ntfs-3g's unreadable folders are symbolic links with its target text.
"""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from vilna_windisk import i18n
from vilna_windisk.scan import FILE_ATTRIBUTE_RECALL_ON_DATA_ACCESS, FILE_ATTRIBUTE_REPARSE_POINT

CLOUD_FOLDER = FILE_ATTRIBUTE_REPARSE_POINT | 0x10  # directory
CLOUD_FILE = FILE_ATTRIBUTE_REPARSE_POINT | FILE_ATTRIBUTE_RECALL_ON_DATA_ACCESS | 0x20
LOCAL_FILE = FILE_ATTRIBUTE_REPARSE_POINT | 0x20


class FakeDisk:
    def __init__(self, root: Path) -> None:
        self.root = root
        self.attrs: dict[str, int] = {}

    def folder(self, rel: str, attrs: int | None = None) -> Path:
        path = self.root / rel
        path.mkdir(parents=True, exist_ok=True)
        if attrs is not None:
            self.attrs[str(path)] = attrs
        return path

    def file(self, rel: str, attrs: int | None = None) -> Path:
        path = self.root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"x")
        if attrs is not None:
            self.attrs[str(path)] = attrs
        return path

    def link(self, rel: str, target: str) -> Path:
        path = self.root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        os.symlink(target, path)
        return path

    def attributes(self, path: str) -> int | None:
        return self.attrs.get(str(path))


@pytest.fixture
def disk(tmp_path: Path) -> FakeDisk:
    return FakeDisk(tmp_path)


@pytest.fixture(autouse=True)
def english():
    i18n.use([])
    yield
    i18n.use([])
