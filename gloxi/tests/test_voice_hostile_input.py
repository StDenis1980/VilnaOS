# SPDX-License-Identifier: GPL-3.0-or-later
"""Voice files and text from outside stay inside the voice folder and the rules."""

from __future__ import annotations

import io
import struct
import tarfile
from dataclasses import replace

import pytest

from gloxi.engine import EngineError
from gloxi.voice import models, speech, store
from gloxi.voice.tts import SpeechError, wav_to_audio

PACK = next(p for p in models.PACKS if p.archive)


def _fetch(folder):
    def fetch(model, dest, **_kw):
        dest.mkdir(parents=True, exist_ok=True)
        target = dest / model.filename
        with tarfile.open(target, "w:bz2") as tar:
            info = tarfile.TarInfo(f"{folder}/tokens.txt")
            info.size = 4
            tar.addfile(info, io.BytesIO(b"a 0\n"))
        return target

    return fetch


@pytest.mark.parametrize("folder", ["../outside", "ABSOLUTE", "a/b", ""])
def test_a_folder_name_cannot_leave_the_voice_folder(tmp_path, folder):
    base = tmp_path / "voice"
    if folder == "ABSOLUTE":
        folder = str(tmp_path / "outside")
    pack = replace(PACK, folder=folder)
    with pytest.raises(EngineError):
        store.install(pack, base, fetch=_fetch(folder))
    assert store.installed(pack, base) is None
    assert {p.name for p in tmp_path.iterdir()} <= {"voice"}
    assert not (tmp_path / "outside").exists()


def test_a_download_that_is_not_the_pinned_file_is_not_installed(tmp_path):
    base = tmp_path / "voice"
    with pytest.raises(EngineError):
        store.install(PACK, base, fetch=_fetch(PACK.folder))
    assert store.installed(PACK, base) is None
    assert not (base / PACK.folder).exists()


def test_a_linked_pack_folder_is_not_trusted_and_remove_keeps_its_target(tmp_path):
    base = tmp_path / "voice"
    base.mkdir()
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / store.MARKER).write_text(PACK.file.sha256 + "\n")
    (base / PACK.folder).symlink_to(outside)
    assert store.installed(PACK, base) is None
    store.remove(PACK, base)
    assert not (base / PACK.folder).exists()
    assert (outside / store.MARKER).exists()


def test_a_short_fmt_chunk_is_a_speech_error():
    data = b"RIFF" + struct.pack("<I", 100) + b"WAVE" + b"fmt " + struct.pack("<I", 16) + b"\0\0"
    with pytest.raises(SpeechError):
        wav_to_audio(data)


def test_a_long_word_is_cut_within_the_limit():
    parts = speech.sentences("а" * 5000)
    assert parts and all(len(p) <= speech.MAX_SENTENCE for p in parts)


def test_control_and_direction_marks_are_not_spoken():
    said = speech.spoken("до\u202eпобачення\x00 світ\u2066")
    assert "\x00" not in said and "\u202e" not in said and "\u2066" not in said
    assert "побачення" in said
