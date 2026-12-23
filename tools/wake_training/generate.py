# SPDX-License-Identifier: GPL-3.0-or-later
"""Synthetic calls ("pos") and near misses ("neg") from free voices."""

import os
import random
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor

import numpy as np
import sherpa_onnx as so

R = 16000
D = os.environ.get("WAKE_WORK", "work")
random.seed(1)
POS = {
    "en": ["Hey Gloxi", "Hey, Gloxi!", "Hay Glocksy", "Gloxi"],
    "es": ["Ei Gloxi", "Hei Glocsi", "Ey Glocsi", "Ola Glocsi", "Oye Glocsi", "Glocsi"],
    "ca": ["Ei Glocsi", "Ei, Gloxi!", "Ep Glocsi", "Hola Glocsi"],
    "gl": ["Ei Gloxi", "Ola Gloxi", "Ola Glocsi"],
    "eu": ["Kaixo Gloksi", "Aizu Gloksi", "Epa Gloksi", "Hei Gloksi"],
    "pt": ["Ei Glocsi", "Olá Glocsi", "Oi Gloxi"],
}
NEG = {
    "en": [
        "Hey Google",
        "Hey Alexa",
        "Hey Siri",
        "Hey Gloria",
        "Hey glossary",
        "Hey Roxy",
        "Hey Lucy",
        "Hello there",
        "Hey galaxy",
        "lock the door",
        "glossy paper",
        "Hey look see",
        "big clocks",
        "Hey Glenda",
        "oxygen",
        "Hey",
    ],
    "es": [
        "Oye Gloria",
        "Ei loco",
        "Hola Lucía",
        "Los coches",
        "Glosario",
        "Ola grande",
        "Ei, Google",
        "Oye, glucosa",
        "Ei",
        "Claro que sí",
    ],
    "ca": [
        "Ei Glòria",
        "Ei Google",
        "Els blocs",
        "Ei lluç",
        "Quin goig",
        "Hola a tothom",
        "Ei",
        "Bona nit",
    ],
    "gl": ["Ola Gloria", "Ei Google", "Os bloques", "Ola a todos", "Que lousa", "Ei"],
    "eu": [
        "Kaixo Gorka",
        "Aizu Google",
        "Kaixo denoi",
        "Zer gertatzen da",
        "Kaixo",
        "Aizu",
        "Gaur goizean",
    ],
    "pt": ["Ei Glória", "Olá a todos", "Ei Google", "Os blocos", "Oi"],
}


def res(a, sr):
    if not sr or not len(a):
        return np.zeros(0, np.float32)
    n = int(len(a) * R / sr)
    return np.interp(np.linspace(0, len(a) - 1, n), np.arange(len(a)), a).astype(
        np.float32
    )


def trim(a):
    a = np.asarray(a, np.float32)
    if not len(a):
        return a
    e = np.abs(a)
    idx = np.where(e > 0.02 * e.max())[0]
    return a[max(idx[0] - 400, 0) : idx[-1] + 800] if len(idx) else a


def espeak(text, v, speed, pitch):
    r = subprocess.run(
        ["espeak-ng", "-v", v, "-s", str(speed), "-p", str(pitch), "--stdout", text],
        capture_output=True,
        check=False,
    )
    a = np.frombuffer(r.stdout[44:], np.int16).astype(np.float32) / 32768
    return trim(res(a, 22050))


out = {"pos": [], "neg": []}  # (group, audio)
# eSpeak
jobs = []
EV = {
    "en": ["en-us", "en-gb"],
    "es": ["es", "es-419"],
    "ca": ["ca"],
    "gl": ["es"],
    "eu": ["eu"],
    "pt": ["pt"],
}
VAR = ["", "+m1", "+m2", "+m3", "+m4", "+m5", "+m7", "+f1", "+f2", "+f3", "+f4", "+f5"]
for kind, tab, n in (("pos", POS, 500), ("neg", NEG, 220)):
    for lang, phr in tab.items():
        for _ in range(n):
            var = random.choice(VAR)
            jobs.append(
                (
                    kind,
                    f"es{var}",
                    random.choice(phr),
                    random.choice(EV[lang]) + var,
                    random.randint(130, 210),
                    random.randint(25, 75),
                )
            )
with ThreadPoolExecutor(4) as ex:
    for (kind, g, *_), a in zip(jobs, ex.map(lambda j: espeak(*j[2:]), jobs)):
        out[kind].append((g, a))
print("espeak done", flush=True)
sys.path.insert(
    0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "../../gloxi/src")
)

from gloxi.voice import phonemes


def say(t, syms, text, espv, sid, speed, sec):
    pts = phonemes.codepoints(
        phonemes.espeak_ipa(text, espv, secondary_stress=sec), syms
    )
    if not pts:
        return None
    c = so.GenerationConfig()
    c.sid = sid
    c.speed = speed
    c.phoneme_codepoints = [pts]
    g = t.generate(text, c)
    return trim(res(np.array(g.samples, np.float32), g.sample_rate))


ESPV = {"en": "en-us", "es": "es", "ca": "ca", "gl": "es", "eu": "eu", "pt": "pt"}
for name, model in (
    ("pau", "vits-piper-ca_ES-upc_pau-x_low"),
    ("carlfm", "vits-piper-es_ES-carlfm-x_low"),
):
    d = f"{D}/{model}"
    onnx = next(f for f in os.listdir(d) if f.endswith(".onnx"))
    syms = phonemes.read_tokens(f"{d}/tokens.txt")
    for ns, nw in ((0.3, 0.6), (0.667, 0.8), (1.0, 1.0)):
        t = so.OfflineTts(
            so.OfflineTtsConfig(
                model=so.OfflineTtsModelConfig(
                    vits=so.OfflineTtsVitsModelConfig(
                        model=f"{d}/{onnx}",
                        tokens=f"{d}/tokens.txt",
                        noise_scale=ns,
                        noise_scale_w=nw,
                    ),
                    num_threads=4,
                )
            )
        )
        for kind, tab, n in (("pos", POS, 90), ("neg", NEG, 40)):
            for _ in range(n):
                l = random.choice(
                    ["es", "ca", "gl"] if name == "carlfm" else ["ca", "ca", "es", "gl"]
                )
                a = say(
                    t,
                    syms,
                    random.choice(tab[l]),
                    ESPV[l],
                    0,
                    random.uniform(0.8, 1.25),
                    True,
                )
                if a is not None:
                    out[kind].append((name, a))
    print(name, "done", flush=True)
d = f"{D}/kokoro-int8-multi-lang-v1_0"
syms = phonemes.read_tokens(f"{d}/tokens.txt")
t = so.OfflineTts(
    so.OfflineTtsConfig(
        model=so.OfflineTtsModelConfig(
            kokoro=so.OfflineTtsKokoroModelConfig(
                model=f"{d}/model.int8.onnx",
                voices=f"{d}/voices.bin",
                tokens=f"{d}/tokens.txt",
            ),
            num_threads=4,
        )
    )
)
for sid in range(53):
    for lang, npos, nneg in (
        ("en", 5, 4),
        ("es", 4, 1),
        ("ca", 3, 1),
        ("gl", 2, 1),
        ("eu", 3, 1),
        ("pt", 2, 0),
    ):
        for kind, tab, n in (("pos", POS, npos), ("neg", NEG, nneg)):
            for _ in range(n):
                a = say(
                    t,
                    syms,
                    random.choice(tab[lang]),
                    ESPV[lang],
                    sid,
                    random.uniform(0.85, 1.25),
                    False,
                )
                if a is not None:
                    out[kind].append((f"k{sid}", a))
    if sid % 10 == 0:
        print("kokoro", sid, flush=True)
for k, v in out.items():
    v = [
        (g, (np.clip(a, -1, 1) * 32767).astype(np.int16))
        for g, a in v
        if 4000 < len(a) < 40000
    ]
    np.savez(
        f"{D}/{k}.npz",
        data=np.concatenate([a for _, a in v]),
        lens=np.array([len(a) for _, a in v]),
        groups=np.array([g for g, _ in v]),
    )
    print(k, len(v), np.median([len(a) for _, a in v]) / R)
