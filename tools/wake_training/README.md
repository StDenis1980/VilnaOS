<!-- SPDX-License-Identifier: GPL-3.0-or-later -->
# The "Hey Gloxi" detector for ca, gl and eu

`gloxi/src/gloxi/voice/wakenet.py` runs it; these scripts make its weights
(`gloxi/src/gloxi/data/wake_hey_gloxi.npz`). About two hours on four CPU cores,
no GPU. Training needs `torch`, `numpy`, `sherpa-onnx` and `espeak-ng`.

## Data (all under `$WAKE_WORK`, nothing in the repository)

| What | Where from | Licence |
|---|---|---|
| Voices for the calls | sherpa-onnx `tts-models`: `kokoro-int8-multi-lang-v1_0`, `vits-piper-ca_ES-upc_pau-x_low`, `vits-piper-es_ES-carlfm-x_low`; and eSpeak NG | Apache-2.0; CC BY-SA 3.0 ES (UPC Festcat); public domain; eSpeak's output is free |
| Real speech without the name, `cv/<lang>_{dev,test}.npy` (16 kHz int16) | Common Voice 17.0, ca, gl, eu, es, first 100 MB of the dev and test archives | CC0-1.0 |
| Words and noise, `sc/` | Speech Commands v0.02 | CC BY 4.0 |

Piper voices fine-tuned from `lessac`, `ryan` or `amy` are not used for training
(ADR 0015, 2.1). No person was recorded.

## Run

    WAKE_WORK=/path python3 generate.py && WAKE_WORK=/path python3 train.py
    WAKE_WORK=/path python3 evaluate.py && WAKE_WORK=/path python3 export.py
