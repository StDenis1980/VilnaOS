#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Hostile tests for Gloxi's voice: WAV parsing, TTS text, model paths and hashes.

No network and no model downloads. Archives, wheels and HTTP bodies are built
in a temporary folder. A WAV header may claim a huge length (10^9 samples, an
hour of sound); the payload itself stays small, so the tests never allocate
gigabytes.
"""

from __future__ import annotations

import hashlib
import io
import stat
import struct
import tarfile
import zipfile
from pathlib import Path

import httpx
import pytest

from gloxi.engine import EngineError, ModelFile, download
from gloxi.voice import language, models, phonemes, speech, store
from gloxi.voice.tts import SpeechError, Synthesizer, wav_to_audio

# An hour of 16-bit mono at 16 kHz, as a header length only.
HOUR_AT_16K = 16_000 * 3600 * 2
BILLION = 10**9


# -- helpers ----------------------------------------------------------------------


def _wav(
    samples: list[int] | None = None,
    *,
    rate: int = 22_050,
    channels: int = 1,
    fmt: int = 1,
    bits: int = 16,
    data_size: int | None = None,
    riff_size: int | None = None,
    fmt_size: int = 16,
    riff: bytes = b"RIFF",
    wave: bytes = b"WAVE",
    omit_fmt: bool = False,
    omit_data: bool = False,
    junk_size: int | None = None,
) -> bytes:
    """A PCM WAV. ``data_size`` and ``riff_size`` may lie; the PCM is ``samples``."""
    samples = [0, 16_384, -32_768] if samples is None else samples
    pcm = struct.pack(f"<{len(samples)}h", *samples) if samples else b""
    width = max(bits // 8, 1)
    byterate = rate * channels * width
    block = max(channels * width, 1)
    fmt_body = struct.pack("<HHIIHH", fmt, channels, rate, byterate, block, bits)
    if fmt_size <= len(fmt_body):
        fmt_body = fmt_body[:fmt_size]
    else:
        fmt_body = fmt_body + b"\x00" * (fmt_size - len(fmt_body))
    parts: list[bytes] = []
    if not omit_fmt:
        parts += [b"fmt ", struct.pack("<I", fmt_size), fmt_body]
    if junk_size is not None:
        parts += [b"JUNK", struct.pack("<I", junk_size)]
    if not omit_data:
        size = len(pcm) if data_size is None else data_size
        parts += [b"data", struct.pack("<I", size), pcm]
    body = b"".join(parts)
    size = 4 + len(body) if riff_size is None else riff_size
    return riff + struct.pack("<I", size) + wave + body


def _archive(path: Path, files: dict[str, bytes], *, extra=None) -> Path:
    with tarfile.open(path, "w:bz2") as tar:
        for name, data in files.items():
            info = tarfile.TarInfo(name)
            info.size = len(data)
            tar.addfile(info, io.BytesIO(data))
        if extra:
            extra(tar)
    return path


def _pack(path: Path, folder: str = "voice-x", *, sha256: str | None = None) -> models.Pack:
    data = path.read_bytes()
    return models.Pack(
        key="x",
        kind="piper",
        file=ModelFile(
            name="X",
            filename=path.name,
            url=f"{models.RELEASES}/x/{path.name}",
            sha256=sha256 or hashlib.sha256(data).hexdigest(),
            size=len(data),
            source="test",
            licence="CC0-1.0",
        ),
        folder=folder,
        author="test",
    )


def _local_fetch(source: Path):
    def fetch(model: ModelFile, dest: Path, **_kw) -> Path:
        dest.mkdir(parents=True, exist_ok=True)
        target = dest / model.filename
        target.write_bytes(source.read_bytes())
        return target

    return fetch


def _fake_espeak(path: Path, script: str) -> str:
    path.write_text("#!/bin/sh\n" + script + "\n", encoding="utf-8")
    path.chmod(path.stat().st_mode | stat.S_IEXEC)
    return str(path)


def _httpx(body: bytes) -> httpx.Client:
    def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, content=body)

    return httpx.Client(transport=httpx.MockTransport(handler))


# -- WAV --------------------------------------------------------------------------


def test_wav_broken_magic_is_refused():
    for data in (
        b"",
        b"nope",
        b"RIFF",
        b"RIFF\x00\x00\x00\x00",
        _wav(riff=b"RIFX"),
        _wav(wave=b"XXXX"),
        b"RIFF\x00\x00\x00\x00WAVE",
    ):
        with pytest.raises(SpeechError, match="WAV"):
            wav_to_audio(data)


def test_wav_zero_sample_rate_is_refused():
    with pytest.raises(SpeechError, match="unexpected WAV format"):
        wav_to_audio(_wav(rate=0))


def test_wav_mono_16bit_pcm_is_accepted():
    audio = wav_to_audio(_wav(channels=1, rate=16_000))
    assert audio.rate == 16_000
    assert list(audio.samples) == [0.0, 0.5, -1.0]


def test_wav_eight_channels_is_refused():
    with pytest.raises(SpeechError, match="unexpected WAV format"):
        wav_to_audio(_wav(channels=8))


def test_wav_zero_channels_and_non_pcm_are_refused():
    for kwargs in (
        {"channels": 0},
        {"channels": 2},
        {"bits": 24},
        {"fmt": 3},
        {"fmt_size": 0},
        {"omit_fmt": True},
    ):
        with pytest.raises(SpeechError, match="unexpected WAV format"):
            wav_to_audio(_wav(**kwargs))


def test_wav_zero_samples_in_the_header():
    audio = wav_to_audio(_wav(samples=[], data_size=0, rate=16_000))
    assert audio.rate == 16_000
    assert len(audio.samples) == 0
    assert audio.seconds == 0.0


def test_wav_billion_samples_in_the_header_does_not_allocate():
    # The data chunk claims 10^9 samples; only three PCM frames are present.
    audio = wav_to_audio(_wav(data_size=BILLION, rate=16_000))
    assert audio.rate == 16_000
    assert list(audio.samples) == [0.0, 0.5, -1.0]


def test_wav_billion_riff_size_still_reads_the_payload():
    audio = wav_to_audio(_wav(riff_size=BILLION))
    assert audio.rate == 22_050
    assert len(audio.samples) == 3


def test_wav_hour_of_silence():
    # One hour at 1 Hz is 3600 zero samples: a tiny file, not 110 MB at 16 kHz.
    audio = wav_to_audio(_wav(samples=[0] * 3600, rate=1))
    assert audio.rate == 1
    assert len(audio.samples) == 3600
    assert audio.seconds == 3600.0
    assert all(s == 0.0 for s in audio.samples)


def test_wav_claimed_hour_at_16khz_does_not_allocate():
    audio = wav_to_audio(_wav(samples=[0, 0, 0, 0], rate=16_000, data_size=HOUR_AT_16K))
    assert audio.rate == 16_000
    assert list(audio.samples) == [0.0, 0.0, 0.0, 0.0]
    assert audio.seconds == pytest.approx(4 / 16_000)


def test_wav_without_a_data_chunk_is_refused():
    with pytest.raises(SpeechError, match="no sound"):
        wav_to_audio(_wav(omit_data=True))


def test_wav_huge_preceding_chunk_does_not_allocate():
    # A JUNK size of 10^9 would hide the data chunk; the parser must not
    # allocate or walk that many bytes. It may raise SpeechError.
    data = _wav(junk_size=BILLION)
    assert len(data) < 1000
    try:
        audio = wav_to_audio(data)
    except SpeechError:
        return
    assert len(audio.samples) <= 3


# -- TTS text: bidi, emoji, 1 MB, mixed languages ---------------------------------


BIDI = "Hello \u202eDLROW\u202c مرحبا שלום"
EMOJI = "Hi 👋🌍🇺🇦 family 👨\u200d👩\u200d👧"
MIXED = "Привіт, hello, ¿qué tal? the weather є добре сьогодні."
MEGABYTE = "a" * (1024 * 1024)
MEGABYTE_UK = "а" * (1024 * 1024)


def test_detect_bidi_and_emoji_do_not_crash():
    assert language.detect(BIDI, fallback="en") in models.LANGUAGES
    assert language.detect(EMOJI, fallback="en") == "en"
    assert language.detect("😀😀😀", fallback="pl") == "pl"
    assert language.detect("\u202e" * 20, fallback="de") == "de"
    # Scripts Gloxi has no voice for do not become Ukrainian just because
    # they are not Latin.
    assert language.detect("هذا نص عربي في هذه الجملة الطويلة", fallback="en") == "en"
    assert language.detect("זהו משפט בעברית עם כמה מילים", fallback="en") == "en"


def test_detect_mixed_languages():
    assert language.detect("Привіт! Як справи сьогодні у місті?", fallback="en") == "uk"
    assert language.detect("Hello, what is the weather like today?", fallback="uk") == "en"
    lang = language.detect(MIXED, fallback="en")
    assert lang in models.LANGUAGES


def test_detect_and_spoken_on_a_megabyte_of_text():
    assert language.detect(MEGABYTE, fallback="en") == "en"
    assert language.detect(MEGABYTE_UK, fallback="en") == "uk"
    spoken = speech.spoken(MEGABYTE)
    assert isinstance(spoken, str)
    assert len(spoken) == len(MEGABYTE)
    parts = speech.sentences(("word, " * 80) + ". " + ("next, " * 80) + ".")
    assert parts
    assert all(len(part) <= speech.MAX_SENTENCE for part in parts)


def test_spoken_and_letters_keep_going_on_bidi_and_emoji():
    assert "Hello" in speech.spoken(BIDI)
    assert "Hi" in speech.spoken(EMOJI)
    assert "привіт" in phonemes.letters("Привіт 👋")
    known = {"a", "h", "i", " ", "п", "р", "и", "в", "і", "т"}
    points = phonemes.codepoints(phonemes.letters("Hi 👋 Привіт"), known)
    assert ord("👋") not in points
    assert points  # Latin and Ukrainian letters that the voice knows remain


def test_sentences_on_a_megabyte_with_spaces_stay_bounded():
    text = ("word " * 200_000) + "end"  # 1_000_003 characters, spaces so it can be cut
    assert len(text) >= 1_000_000
    parts = speech.sentences(text)
    assert parts
    assert all(len(part) <= speech.MAX_SENTENCE for part in parts)
    assert sum(len(part) for part in parts) <= len(text)


def test_espeak_reads_text_from_stdin_not_the_command_line(tmp_path: Path):
    argv_log = tmp_path / "argv"
    stdin_log = tmp_path / "stdin"
    script = (
        f"printf '%s\\0' \"$@\" > {argv_log.as_posix()}\n"
        f"cat > {stdin_log.as_posix()}\n"
        "printf 'həˈləʊ\\n'\n"
    )
    binary = _fake_espeak(tmp_path / "espeak-ng", script)
    payload = "hello; rm -rf / --option \u202e 👋 " + "а" * 100
    ipa = phonemes.espeak_ipa(payload, "en-us", binary=binary)
    assert "həˈləʊ" in ipa or "hələʊ" in ipa.replace("ˈ", "")
    argv = argv_log.read_bytes()
    assert payload.encode() not in argv
    assert stdin_log.read_text(encoding="utf-8") == payload


def test_synthesizer_espeak_handles_hostile_text(tmp_path: Path):
    wav = _wav(samples=[0, 0, 1000], rate=22_050)
    # A quoted heredoc-free dump of the WAV the fake "espeak-ng --stdout" writes.
    blob = tmp_path / "out.wav"
    blob.write_bytes(wav)
    script = f"cat >/dev/null; cat {blob.as_posix()}\n"
    synth = Synthesizer(tmp_path, espeak=_fake_espeak(tmp_path / "espeak-ng", script))
    for text, lang in (
        (BIDI, "de"),
        (EMOJI, "pl"),
        (MIXED, "cs"),
        ("x" * 100_000, "ro"),
    ):
        audio = synth.synthesize(text, lang)
        assert audio.rate == 22_050
        assert len(audio.samples) == 3


def test_hanging_espeak_is_a_phoneme_error(tmp_path: Path):
    # Synthesizer._espeak uses a fixed 20 s timeout; only the phonemizer's
    # timeout is short enough to keep this test quick.
    binary = _fake_espeak(tmp_path / "espeak-ng", "sleep 30\n")
    with pytest.raises(phonemes.PhonemeError):
        phonemes.espeak_ipa("hello", "en-us", binary=binary, timeout=0.2)


# -- model paths: .. and symlinks -------------------------------------------------


def test_unpack_refuses_a_symlink(tmp_path: Path):
    def link(tar: tarfile.TarFile) -> None:
        info = tarfile.TarInfo("voice-x/evil")
        info.type = tarfile.SYMTYPE
        info.linkname = "/etc/passwd"
        tar.addfile(info)

    src = _archive(tmp_path / "pack.tar.bz2", {"voice-x/a.onnx": b"m"}, extra=link)
    with pytest.raises(EngineError, match="unexpected entry"):
        store.install(_pack(src), tmp_path / "voice", fetch=_local_fetch(src))
    assert not (tmp_path / "voice" / "voice-x").exists()


def test_unpack_refuses_dotdot_paths(tmp_path: Path):
    src = _archive(tmp_path / "pack.tar.bz2", {"voice-x/../../escape.txt": b"x"})
    with pytest.raises(EngineError):
        store.install(_pack(src), tmp_path / "voice", fetch=_local_fetch(src))
    assert not (tmp_path / "escape.txt").exists()
    assert not (tmp_path / "voice" / "escape.txt").exists()
    assert not (tmp_path / "voice" / "voice-x").exists()


def test_unpack_skips_absolute_paths_outside_the_top_folder(tmp_path: Path):
    outside = tmp_path / "absolute_escape.txt"
    src = _archive(
        tmp_path / "pack.tar.bz2",
        {
            "voice-x/a.onnx": b"ok",
            str(outside): b"no",
        },
    )
    folder = store.install(_pack(src), tmp_path / "voice", fetch=_local_fetch(src))
    assert (folder / "a.onnx").read_bytes() == b"ok"
    assert not outside.exists()


def test_wheel_member_with_dotdot_stays_inside_dest(tmp_path: Path):
    src = tmp_path / "x-1.0-py3-none-any.whl"
    with zipfile.ZipFile(src, "w") as zf:
        zf.writestr("../evil.txt", b"pwn")
        zf.writestr("pkg/data.bin", b"ok")
    dest = tmp_path / "out"
    store.take(src, dest, ("../evil.txt", "pkg/data.bin"), limit=1000)
    names = {p.name for p in dest.iterdir()}
    assert "evil.txt" in names
    assert "data.bin" in names
    assert not (tmp_path / "evil.txt").exists()
    assert not (tmp_path.parent / "evil.txt").exists()


# -- model manifest (the .gloxi-pack hash) ----------------------------------------


def test_installed_rejects_a_marker_with_the_wrong_hash(tmp_path: Path):
    src = _archive(tmp_path / "pack.tar.bz2", {"voice-x/a.onnx": b"model"})
    pack = _pack(src)
    base = tmp_path / "voice"
    folder = store.install(pack, base, fetch=_local_fetch(src))
    assert store.installed(pack, base) == folder

    (folder / store.MARKER).write_text("ff" * 32 + "\n", encoding="utf-8")
    assert store.installed(pack, base) is None

    (folder / store.MARKER).write_text(pack.file.sha256.upper() + "\n", encoding="utf-8")
    assert store.installed(pack, base) is None

    (folder / store.MARKER).unlink()
    assert store.installed(pack, base) is None

    (folder / store.MARKER).write_text(pack.file.sha256 + "\n", encoding="utf-8")
    assert store.installed(pack, base) == folder


def test_a_planted_folder_with_a_foreign_hash_is_not_installed(tmp_path: Path):
    pack = _pack(
        _archive(tmp_path / "pack.tar.bz2", {"voice-x/a.onnx": b"model"}),
    )
    folder = tmp_path / "voice" / pack.folder
    folder.mkdir(parents=True)
    (folder / "a.onnx").write_bytes(b"model")
    (folder / store.MARKER).write_text("0" * 64 + "\n", encoding="utf-8")
    assert store.installed(pack, tmp_path / "voice") is None
    synth = Synthesizer(tmp_path / "voice")
    # The Piper Ukrainian pack is missing (wrong marker / different folder):
    # the synthesizer falls back to eSpeak NG instead of loading the files.
    assert synth.voice("uk").pack is None


def test_download_rejects_a_body_with_the_wrong_hash(tmp_path: Path):
    body = b"this is not the pinned model"
    model = ModelFile(
        name="X",
        filename="x.bin",
        url="https://example.test/x.bin",
        sha256="ab" * 32,
        size=len(body),
        source="test",
        licence="CC0-1.0",
    )
    with pytest.raises(EngineError, match="not the expected one"):
        download(model, tmp_path, client=_httpx(body))
    assert list(tmp_path.iterdir()) == []


def test_download_accepts_a_body_with_the_pinned_hash(tmp_path: Path):
    body = b"the pinned model"
    model = ModelFile(
        name="X",
        filename="x.bin",
        url="https://example.test/x.bin",
        sha256=hashlib.sha256(body).hexdigest(),
        size=len(body),
        source="test",
        licence="CC0-1.0",
    )
    path = download(model, tmp_path, client=_httpx(body))
    assert path.read_bytes() == body
    assert not path.with_name(path.name + ".part").exists()
