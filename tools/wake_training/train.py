# SPDX-License-Identifier: GPL-3.0-or-later
"""Trains the detector; writes net1.pt and net2.pt (after hard negatives)."""

import glob
import random

import numpy as np
import torch
import torch.nn.functional as F
from common import *

torch.set_num_threads(4)
torch.manual_seed(0)
rng = np.random.default_rng(0)
pos, pg = load_pack(D + "/pos.npz")
neg, ng = load_pack(D + "/neg.npz")
pos_tr = [a for a, g in zip(pos, pg) if g not in HELD]
neg_tr = [a for a, g in zip(neg, ng) if g not in HELD]
cv = [np.load(f"{D}/cv/{l}_dev.npy") for l in ["ca", "gl", "eu", "es"]]
noise = noises()
words = [
    readwav(f)
    for f in random.Random(0).sample(glob.glob(D + "/sc/[a-z]*/*.wav"), 12000)
]
print("train pos", len(pos_tr), "neg", len(neg_tr), flush=True)


def stretch(a, r):
    n = int(len(a) / r)
    return np.interp(np.linspace(0, len(a) - 1, n), np.arange(len(a)), a).astype(
        np.float32
    )


def crop(src, n=WIN):
    i = rng.integers(0, len(src) - n)
    return f32(src[i : i + n])


def place(a, out, end):
    s = end - len(a)
    a0 = max(0, -s)
    s = max(s, 0)
    e = min(end, WIN)
    seg = a[a0 : a0 + e - s]
    out[s : s + len(seg)] += seg


def rms(a):
    return float(np.sqrt(np.mean(a * a)) + 1e-5)


def sample(kind, hard):
    x = np.zeros(WIN, np.float32)
    if kind == "pos" or kind == "part":
        a = stretch(f32(pos_tr[rng.integers(len(pos_tr))]), rng.uniform(0.85, 1.18))
        a = a / rms(a) * 10 ** rng.uniform(-1.9, -0.8)
        if kind == "part":  # only the start or only the end of the call
            k = int(len(a) * rng.uniform(0.3, 0.55))
            a = a[:k] if rng.random() < 0.5 else a[-k:]
        # speech before the call, so context does not give it away
        if rng.random() < 0.3:
            b = crop(cv[rng.integers(4)])
            b = b / rms(b) * rms(a) * rng.uniform(0.3, 1.0)
            cut = max(WIN - len(a) - rng.integers(1000, 6000), 0)
            x[:cut] += b[:cut]
        place(a, x, WIN - rng.integers(0, 4800))
    elif kind == "cv":
        x = crop(cv[rng.integers(4)]).copy()
    elif kind == "tts":
        a = stretch(f32(neg_tr[rng.integers(len(neg_tr))]), rng.uniform(0.85, 1.18))
        a = a / rms(a) * 10 ** rng.uniform(-1.9, -0.8)
        place(a, x, WIN - rng.integers(0, 6400))
    elif kind == "word":
        a = f32(words[rng.integers(len(words))])
        place(a, x, WIN - rng.integers(0, 8000))
    elif kind == "hard":
        x = hard[rng.integers(len(hard))].astype(np.float32) / 32768
    else:
        x[:] = 0
    r = rng.random()
    if r < 0.7:
        nz = (
            crop(noise[rng.integers(len(noise))])
            if rng.random() < 0.6
            else rng.standard_normal(WIN).astype(np.float32)
        )
        x = x + nz / rms(nz) * rms(
            x[x != 0] if np.any(x) else np.array([0.01])
        ) * 10 ** (-rng.uniform(5, 30) / 20)
    elif r < 0.8:
        b = crop(cv[rng.integers(4)])
        x = x + b / rms(b) * rms(x) * 10 ** (-rng.uniform(12, 25) / 20)
    x = x + rng.standard_normal(WIN).astype(np.float32) * 10 ** rng.uniform(-4.5, -3)
    return np.clip(x * 10 ** rng.uniform(-0.5, 0.3), -1, 1)


def reverb(x):
    n = 4000
    k = int(x.shape[0] * 0.35)
    idx = torch.randperm(x.shape[0])[:k]
    t = torch.arange(n) / R
    rt = torch.rand(k, 1) * 0.4 + 0.1
    ir = torch.randn(k, n) * torch.exp(-6.9 * t / rt) * (torch.rand(k, 1) * 0.12 + 0.02)
    ir[:, 0] = 1
    L = WIN + n
    y = torch.fft.irfft(torch.fft.rfft(x[idx], L) * torch.fft.rfft(ir, L), L)[:, :WIN]
    x[idx] = (y / (y.abs().amax(1, keepdim=True) + 1e-6)) * x[idx].abs().amax(
        1, keepdim=True
    )
    return x


MIX = [("pos", 80), ("part", 20), ("cv", 100), ("tts", 30), ("word", 30), ("sil", 4)]


def batch(hard):
    xs = []
    ys = []
    for k, n in MIX:
        if hard is not None and k == "cv":
            n = 60
        for _ in range(n):
            xs.append(sample(k, hard))
            ys.append(1.0 if k == "pos" else 0.0)
    if hard is not None:
        for _ in range(40):
            xs.append(sample("hard", hard))
            ys.append(0.0)
    x = reverb(torch.from_numpy(np.stack(xs)))
    y = norm(logmel(x))
    # SpecAugment
    for i in range(0, len(xs), 2):
        f = int(rng.integers(0, 6))
        f0 = int(rng.integers(0, NMEL - 6))
        y[i, f0 : f0 + f] = 0
        t = int(rng.integers(0, 12))
        t0 = int(rng.integers(0, y.shape[2] - 12))
        y[i, :, t0 : t0 + t] = 0
    return y, torch.tensor(ys)


def train(net, steps, hard, lr):
    opt = torch.optim.AdamW(net.parameters(), lr=lr, weight_decay=0.02)
    sch = torch.optim.lr_scheduler.OneCycleLR(opt, lr, total_steps=steps, pct_start=0.1)
    net.train()
    for s in range(steps):
        y, t = batch(hard)
        out = net(y)
        loss = F.binary_cross_entropy_with_logits(
            out, t, weight=torch.where(t > 0, 1.0, 1.5)
        )
        opt.zero_grad()
        loss.backward()
        opt.step()
        sch.step()
        if s % 200 == 0:
            print(s, round(loss.item(), 4), flush=True)


net = Net()
print("params", sum(p.numel() for p in net.parameters()), flush=True)
train(net, 2400, None, 4e-3)
torch.save(net.state_dict(), D + "/net1.pt")
# hard negatives: windows of real speech (dev) that score high
hard = []
for a in cv:
    s = scan(net, a)
    idx = np.argsort(s)[::-1][:1500]
    idx = idx[s[idx] > 0.1]
    hard += [a[i * 2560 : i * 2560 + WIN].copy() for i in idx]
print("hard", len(hard), flush=True)
if hard:
    train(net, 1600, hard, 2e-3)
torch.save(net.state_dict(), D + "/net2.pt")
