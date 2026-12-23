# SPDX-License-Identifier: GPL-3.0-or-later
"""net2.pt into the NumPy weights that ship with Gloxi."""

import os

import numpy as np
import torch
from common import *

n = Net()
n.load_state_dict(torch.load(D + "/net2.pt"))
n.eval()
d = {
    k: v.numpy().astype(np.float32)
    for k, v in n.state_dict().items()
    if "num_batches" not in k
}
np.savez_compressed(
    os.path.join(
        os.path.dirname(os.path.abspath(__file__)),
        "../../gloxi/src/gloxi/data/wake_hey_gloxi.npz",
    ),
    **d,
)
