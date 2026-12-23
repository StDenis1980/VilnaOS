# SPDX-License-Identifier: GPL-3.0-or-later
"""Features and network of the "Hey Gloxi" detector (training side)."""

import glob
import os
import wave

import numpy as np
import torch
from torch import nn

D = os.environ.get("WAKE_WORK", "work")
HELD = {f"k{i}" for i in range(45, 53)} | {
    "es+f5",
    "es+m7",
}  # voices kept out of training
R = 16000
WIN = 25600
N_FFT = 512
HOP = 160
NMEL = 40


def melbank():
    def m(f):
        return 2595 * np.log10(1 + f / 700)

    def im(x):
        return 700 * (10 ** (x / 2595) - 1)

    pts = im(np.linspace(m(60), m(7600), NMEL + 2))
    f = np.arange(N_FFT // 2 + 1) * R / N_FFT
    fb = np.zeros((NMEL, len(f)), np.float32)
    for i in range(NMEL):
        a, b, c = pts[i : i + 3]
        fb[i] = np.clip(np.minimum((f - a) / (b - a), (c - f) / (c - b)), 0, None)
    return fb


FB = torch.from_numpy(melbank())
HANN = torch.hann_window(400, periodic=False)


def logmel(x):  # [B,T] float in -1..1 -> [B,40,frames]
    fr = x.unfold(1, 400, HOP) * HANN
    p = torch.fft.rfft(fr, N_FFT).abs() ** 2
    y = torch.log(p @ FB.T + 1e-6).transpose(1, 2)
    return y


def norm(y):
    return (y - y.mean((1, 2), keepdim=True)) / 4.0


class Net(nn.Module):
    def __init__(s, c=48):
        super().__init__()

        def ds(i, o, st):
            return nn.Sequential(
                nn.Conv2d(i, i, 3, st, 1, groups=i, bias=False),
                nn.BatchNorm2d(i),
                nn.ReLU(),
                nn.Conv2d(i, o, 1, bias=False),
                nn.BatchNorm2d(o),
                nn.ReLU(),
            )

        s.stem = nn.Sequential(
            nn.Conv2d(1, 32, 3, 2, 1, bias=False), nn.BatchNorm2d(32), nn.ReLU()
        )
        s.body = nn.Sequential(
            ds(32, c, 1), ds(c, c, 2), ds(c, c, 1), ds(c, c, (2, 1)), ds(c, c, 1)
        )
        s.head = nn.Sequential(
            nn.Dropout(0.2), nn.Linear(c * 5, 64), nn.ReLU(), nn.Linear(64, 1)
        )

    def forward(s, x):
        h = s.body(s.stem(x.unsqueeze(1)))  # [B,c,freq=5,time]
        h = h.amax(3).flatten(1)  # keeps where in frequency
        return s.head(h)[:, 0]


def load_pack(p):
    d = np.load(p)
    data = d["data"]
    lens = d["lens"]
    off = np.concatenate([[0], np.cumsum(lens)])
    return [data[off[i] : off[i + 1]] for i in range(len(lens))], d["groups"]


def f32(a):
    return a.astype(np.float32) / 32768


def readwav(path):
    with wave.open(path) as w:
        return np.frombuffer(w.readframes(w.getnframes()), np.int16)


def noises():
    return [readwav(f) for f in sorted(glob.glob(D + "/sc/_background_noise_/*.wav"))]


def scan(net, audio, hop=2560, bs=512):
    """The score of every window of a long recording."""
    out = []
    with torch.no_grad():
        for i in range(0, len(audio) - WIN, hop * bs):
            w = torch.from_numpy(f32(audio[i : i + hop * (bs - 1) + WIN])).unfold(
                0, WIN, hop
            )
            out.append(torch.sigmoid(net(norm(logmel(w)))).numpy())
    return np.concatenate(out)
