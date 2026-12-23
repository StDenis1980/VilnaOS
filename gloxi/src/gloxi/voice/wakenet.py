# SPDX-License-Identifier: GPL-3.0-or-later
"""Gloxi's own "Hey Gloxi" detector for Catalan, Galician and Basque.

Parakeet does not hear those three, so the transcript match of ``wake.py``
misses the name. This is a small network (30 thousand numbers, 120 KB) that
answers one question about 1.6 seconds of sound: does it end with a greeting
and "Gloxi"? It turns no speech into text. We trained it ourselves (ADR 0015):
the calls are synthetic (eSpeak NG, Kokoro-82M, two Piper voices trained from
scratch), the other speech is Common Voice (CC0) and Speech Commands
(CC BY 4.0). No person's voice was recorded for it.

The network is evaluated with NumPy alone: a few milliseconds per window.
"""

from __future__ import annotations

from collections.abc import Sequence
from pathlib import Path

import numpy as np
from numpy.lib.stride_tricks import sliding_window_view

WEIGHTS = Path(__file__).resolve().parent.parent / "data" / "wake_hey_gloxi.npz"
RATE = 16_000
WINDOW = 25_600  # 1.6 s
HOP = 1_600  # a window every 0.1 s
# Measured on 15.6 hours of real speech (Common Voice test): at most 0.3 false
# calls an hour at this score.
THRESHOLD = 0.85

_FFT, _FRAME, _STEP, _MELS = 512, 400, 160, 40


def _mel_bank() -> np.ndarray:
    def mel(f):
        return 2595 * np.log10(1 + f / 700)

    points = 700 * (10 ** (np.linspace(mel(60), mel(7600), _MELS + 2) / 2595) - 1)
    freqs = np.arange(_FFT // 2 + 1) * RATE / _FFT
    bank = np.zeros((_MELS, len(freqs)), np.float32)
    for i in range(_MELS):
        low, mid, high = points[i : i + 3]
        rise, fall = (freqs - low) / (mid - low), (high - freqs) / (high - mid)
        bank[i] = np.clip(np.minimum(rise, fall), 0, None)
    return bank


def _features(windows: np.ndarray) -> np.ndarray:
    """[n, samples] to [n, 40 bands, frames], the level of each window taken out."""
    hann = (0.5 - 0.5 * np.cos(2 * np.pi * np.arange(_FRAME) / (_FRAME - 1))).astype(np.float32)
    frames = sliding_window_view(windows, _FRAME, axis=1)[:, ::_STEP] * hann
    power = np.abs(np.fft.rfft(frames, _FFT)) ** 2
    mels = np.log(power @ _mel_bank().T + 1e-6).astype(np.float32).transpose(0, 2, 1)
    return (mels - mels.mean(axis=(1, 2), keepdims=True)) / 4.0


class WakeNet:
    def __init__(self, path: Path = WEIGHTS) -> None:
        with np.load(path, allow_pickle=False) as data:
            self.w = {name: data[name] for name in data.files}

    def _norm(self, x: np.ndarray, name: str) -> np.ndarray:
        w = self.w
        scale = w[f"{name}.weight"] / np.sqrt(w[f"{name}.running_var"] + 1e-5)
        shift = w[f"{name}.bias"] - w[f"{name}.running_mean"] * scale
        return np.maximum(x * scale[:, None, None] + shift[:, None, None], 0)

    def _spatial(self, x: np.ndarray, name: str, stride: tuple[int, int]) -> np.ndarray:
        """A 3x3 convolution with padding 1: the stem (one input) or a depthwise one."""
        kernel = self.w[f"{name}.weight"]
        padded = np.pad(x, ((0, 0), (0, 0), (1, 1), (1, 1)))
        patches = sliding_window_view(padded, (3, 3), axis=(2, 3))[:, :, :: stride[0], :: stride[1]]
        if x.shape[1] == 1:  # stem: every output channel reads the one input
            return np.einsum("nchwij,ocij->nohw", patches, kernel, optimize=True)
        return np.einsum("nchwij,cij->nchw", patches, kernel[:, 0], optimize=True)

    def scores(self, windows: np.ndarray) -> np.ndarray:
        """The score (0 to 1) of each window of ``WINDOW`` samples."""
        w = self.w
        x = _features(windows)[:, None]
        x = self._norm(self._spatial(x, "stem.0", (2, 2)), "stem.1")
        for i, stride in enumerate([(1, 1), (2, 2), (1, 1), (2, 1), (1, 1)]):
            x = self._norm(self._spatial(x, f"body.{i}.0", stride), f"body.{i}.1")
            point = w[f"body.{i}.3.weight"][:, :, 0, 0]
            x = np.einsum("nchw,oc->nohw", x, point, optimize=True)
            x = self._norm(x, f"body.{i}.4")
        flat = x.max(axis=3).reshape(len(x), -1)
        hidden = np.maximum(flat @ w["head.1.weight"].T + w["head.1.bias"], 0)
        logit = hidden @ w["head.3.weight"].T + w["head.3.bias"]
        return 1 / (1 + np.exp(-logit[:, 0]))

    def heard(self, sound: Sequence[float], threshold: float = THRESHOLD) -> bool:
        """Whether one short phrase holds the call; quiet is put around it."""
        noise = np.random.default_rng(0).standard_normal(WINDOW + len(sound) + 8_000) * 1e-4
        noise = noise.astype(np.float32)
        noise[WINDOW - 8_000 : WINDOW - 8_000 + len(sound)] += np.asarray(sound, np.float32)
        try:
            windows = sliding_window_view(noise, WINDOW)[::HOP]
            for start in range(0, len(windows), 8):  # in pieces: little memory
                if float(self.scores(windows[start : start + 8]).max()) >= threshold:
                    return True
            return False
        finally:
            noise[:] = 0  # the sound does not stay in memory (ADR 0015)
