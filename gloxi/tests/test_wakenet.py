# SPDX-License-Identifier: GPL-3.0-or-later
"""Gloxi's own "Hey Gloxi" detector: it hears a spoken call and not noise."""

import shutil
import subprocess

import pytest

np = pytest.importorskip("numpy")

from gloxi.voice.wakenet import WINDOW, WakeNet  # noqa: E402


def say(text: str, voice: str):
    out = subprocess.run(
        ["espeak-ng", "-v", voice, "--stdout", text], capture_output=True, check=True
    ).stdout[44:]
    sound = np.frombuffer(out, np.int16).astype(np.float32) / 32768  # 22.05 kHz
    size = int(len(sound) * 16_000 / 22_050)
    return np.interp(np.linspace(0, len(sound) - 1, size), np.arange(len(sound)), sound)


def test_noise_and_quiet_are_not_the_call():
    net = WakeNet()
    noise = np.random.default_rng(1).standard_normal((4, WINDOW)) * 0.05
    assert net.scores(noise.astype(np.float32)).max() < 0.5
    assert not net.heard([0.0] * WINDOW)


@pytest.mark.skipif(shutil.which("espeak-ng") is None, reason="eSpeak NG is not installed")
def test_the_call_is_heard_and_other_words_are_not():
    net = WakeNet()
    assert net.heard(say("Ei Gloxi", "ca") * 0.5)
    assert net.heard(say("Kaixo Gloksi", "eu") * 0.5)
    assert not net.heard(say("Bon dia a tothom", "ca") * 0.5)
