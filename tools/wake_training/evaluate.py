# SPDX-License-Identifier: GPL-3.0-or-later
"""False calls an hour on real speech, and hits on voices kept out of training."""

import numpy as np
import torch
from common import *

TH = [0.5, 0.7, 0.85, 0.92, 0.97, 0.99]
net = Net()
net.load_state_dict(torch.load(D + "/net2.pt"))
net.eval()


def events(scores, th, refractory=10):
    n = i = 0
    while i < len(scores):
        if scores[i] > th:
            n += 1
            i += refractory
        else:
            i += 1
    return n


for lang in ["ca", "gl", "eu", "es"]:
    audio = np.load(f"{D}/cv/{lang}_test.npy")
    s, hours = scan(net, audio), len(audio) / R / 3600
    print(
        "false/h",
        lang,
        f"{hours:.1f}h",
        {t: round(events(s, t) / hours, 2) for t in TH},
    )

pos, groups = load_pack(D + "/pos.npz")
noise = noises()
rng = np.random.default_rng(5)
for name, prefix in (("kokoro", "k"), ("espeak", "es")):
    for snr in (None, 20, 10):
        best = []
        for a, g in zip(pos, groups):
            if g not in HELD or not g.startswith(prefix):
                continue
            x = f32(a)
            x = x / np.sqrt(np.mean(x * x)) * 0.05
            full = np.concatenate([np.zeros(20000), x, np.zeros(12000)]).astype(
                np.float32
            )
            if snr is not None:
                n = noise[rng.integers(len(noise))]
                i = rng.integers(0, len(n) - len(full))
                n = f32(n[i : i + len(full)])
                full += n / (np.sqrt(np.mean(n * n)) + 1e-6) * 0.05 * 10 ** (-snr / 20)
            full += rng.standard_normal(len(full)).astype(np.float32) * 1e-4
            sound = (np.clip(full, -1, 1) * 32767).astype(np.int16)
            best.append(scan(net, sound, hop=1600).max())
        r = np.array(best)
        print(
            "hit", name, snr, len(r), {t: round(float((r > t).mean()), 3) for t in TH}
        )
