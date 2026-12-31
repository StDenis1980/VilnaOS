# SPDX-License-Identifier: GPL-3.0-or-later
"""Grouping, names, the confinement and the catalogues: no OCR programs needed."""

import os
import subprocess
import sys
from importlib import resources
from pathlib import Path

import pytest

from vilna_pdf_search import core, i18n


def test_other_files_are_refused():
    with pytest.raises(core.Failed):
        core.documents([Path("a.pdf"), Path("b.docx")])


def test_a_read_only_folder_sends_the_result_to_documents(tmp_path):
    made = tmp_path / "made.pdf"
    made.write_bytes(b"%PDF")
    documents = tmp_path / "documents"
    documents.mkdir()
    original = tmp_path / "no such folder" / "scan.pdf"
    assert core.save_new(made, original, documents).parent == documents


def test_the_recognition_cannot_read_other_files(tmp_path):
    (tmp_path / "private.txt").write_text("secret")
    work = tmp_path / "work"
    work.mkdir()
    code = f"open({str(tmp_path / 'private.txt')!r}).read()"
    command = [sys.executable, "-m", "vilna_pdf_search.confine", str(work)]
    done = subprocess.run([*command, sys.executable, "-c", code], capture_output=True)
    probe = f"from vilna_pdf_search import confine; print(confine.restrict({str(work)!r}))"
    confined = subprocess.run([sys.executable, "-c", probe], capture_output=True, text=True)
    if confined.stdout.strip() != "True":
        pytest.skip("this kernel has no Landlock")
    assert done.returncode != 0 and b"PermissionError" in done.stderr


def test_every_language_translates_every_message():
    keys = set(i18n.load(["uk"]))
    assert set(core.ERRORS.values()) <= keys
    for po in resources.files("vilna_pdf_search.locale").iterdir():
        if po.name.endswith(".po"):
            catalog = i18n.parse_po(po.read_text(encoding="utf-8"))
            assert set(catalog) == keys, po.name
            for msgid, msgstr in catalog.items():
                for name in ("{blank}", "{pages}"):
                    assert (name in msgid) == (name in msgstr), (po.name, msgid)


@pytest.mark.skipif(os.uname().machine != "x86_64", reason="the filter is for x86_64")
def test_the_recognition_can_make_no_sockets(tmp_path):
    for family in ("AF_UNIX", "AF_INET"):
        code = f"import socket; socket.socket(socket.{family}, socket.SOCK_DGRAM)"
        command = [sys.executable, "-m", "vilna_pdf_search.confine", str(tmp_path)]
        done = subprocess.run([*command, sys.executable, "-c", code], capture_output=True)
        assert done.returncode != 0 and b"PermissionError" in done.stderr, family


def test_the_window_is_not_a_program_that_opens_files():
    # Found in a VM: a MimeType here makes "Open" on the finished PDF ask which program.
    desktop = Path(__file__).parents[1] / "data" / "io.github.stdenis1980.VilnaPdfSearch.desktop"
    assert "\nMimeType=" not in desktop.read_text(encoding="utf-8")
